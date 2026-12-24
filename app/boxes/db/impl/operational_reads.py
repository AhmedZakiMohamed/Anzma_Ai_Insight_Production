"""Shared deterministic operational reads (Step 3: Chat, Dashboard and the Alerts API use ONE owner for each metric).

Every function takes ``c``, a psycopg dict-row connection or cursor (``c.execute(...)`` returns a cursor), and a plain
scope: ``building_id`` (None = all) and ``allowed_systems`` (None = every system, else the system codes the caller may
see). Nothing here knows about HTTP, chat or authorization objects; the callers resolve the scope first.

Metric definitions (one meaning each; a different question is a different function):

* open incidents ........ ``open_incident_counts`` / ``open_incident_rows``: status <> 'resolved', location in the
  building, never an incident that has an alert outside the allowed systems/building. No time window (as the Dashboard tile).
* alert events .......... ``alert_event_counts``: the Dashboard KPIs ``alerts_raised`` (events with severity warning or
  critical) and ``critical_alerts`` (severity critical) over ``event_records`` in [start, end), via ``dashboard_core``.
* alert records ......... ``alert_record_page``: rows of the ``alerts`` table (what the Alerts API lists), with an optional
  window on ``first_ts``. NOT the same number as the event KPIs; callers must label which one they report.
* windows ............... ``overview_window``: the Dashboard's: end = newest stored record + 1 s, start = newest - hours.
  Never the wall clock.
* camera state .......... ``camera_status``: the newest camera_offline/camera_online event per camera (the Dashboard's
  ``latest_fault_state`` rule, ties broken by event_id), inside the building/system scope.
* latest readings ....... ``latest_metric_reading``: newest valid (``v_telemetry_valid``, quality <> BAD) reading.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.boxes.config.api import FAULT_RECOVERY_PAIRS
from app.boxes.db.impl import dashboard_core as dc

CAMERA_PAIR = tuple(pair for pair in FAULT_RECOVERY_PAIRS if pair[0] == "camera_offline")
CAMERA_SYSTEM = "CCTV"


class _Reader:
    """One ``execute(...)`` that always returns a cursor, whatever the caller holds: a psycopg v3 connection or cursor
    (``execute`` returns one) or a psycopg2 cursor (``execute`` returns None; the driver is the DB box's choice)."""

    def __init__(self, c):
        self._c = c

    def execute(self, sql, params=None):
        result = self._c.execute(sql, params if params is not None else {})
        return self._c if result is None else result


def _reader(c) -> _Reader:
    return c if isinstance(c, _Reader) else _Reader(c)


def _rows(c, sql: str, params: dict | None = None) -> list[dict]:
    return _reader(c).execute(sql, params or {}).fetchall()


def building_id_for_code(c, building_code: str):
    """The building_id of a building code, or None when the code is unknown."""
    row = _reader(c).execute("SELECT building_id FROM buildings WHERE building_code = %s", (building_code,)).fetchone()
    return row["building_id"] if row else None


def _systems(allowed_systems) -> list[str] | None:
    return None if allowed_systems is None else list(allowed_systems)


# ---------------------------------------------------------------- window
def overview_window(c, hours: int):
    """(start, end, last) of the Dashboard overview window; raises ``dashboard_core.NoDataError`` on an empty database."""
    _, last = dc._data_extent(_reader(c))
    return last - timedelta(hours=hours), last + timedelta(seconds=1), last


def data_freshness(c, *, building_id, allowed_systems) -> dict:
    """The newest stored telemetry or event per system (never later than now) and the global stale limits in force."""
    rows = _rows(c, """SELECT st.code AS system, max(d.ts) AS latest
          FROM (SELECT asset_id, ts FROM v_telemetry_valid WHERE ts <= now()
                UNION ALL SELECT asset_id, ts FROM event_records WHERE ts <= now()) d
          JOIN assets a USING (asset_id) JOIN system_types st USING (system_type_id)
          JOIN locations l ON l.location_id = a.location_id
         WHERE (%(building)s::bigint IS NULL OR l.building_id = %(building)s::bigint)
           AND (%(allowed_systems)s::text[] IS NULL OR st.code = ANY(%(allowed_systems)s::text[]))
         GROUP BY st.code""", {"building": building_id, "allowed_systems": _systems(allowed_systems)})
    limits = _rows(c, """SELECT record_kind, (expected_interval_seconds * stale_multiplier)::int AS stale_s
          FROM reporting_expectations
         WHERE scope = 'GLOBAL' AND record_kind IN ('telemetry','event') AND valid_from <= now()
           AND (valid_to IS NULL OR valid_to > now())
         ORDER BY priority, expectation_id""", {})
    return {"latest_by_system": {r["system"]: r["latest"] for r in rows},
            **{f"{r['record_kind']}_stale_s": r["stale_s"] for r in limits}}


# ---------------------------------------------------------------- incidents
# Moved verbatim from the Dashboard overview "open incidents" tile: the one incident scope predicate (tables: incidents i,
# locations il). Scoped callers never see an incident that has any alert outside their systems or building.
INCIDENT_SCOPE_SQL = """(%(building)s::bigint IS NULL OR il.building_id=%(building)s)
                AND (%(allowed_systems)s::text[] IS NULL OR EXISTS (
                    SELECT 1 FROM alerts ial JOIN assets ia USING (asset_id)
                    JOIN system_types ist USING (system_type_id)
                    WHERE ial.incident_id=i.incident_id AND ist.code=ANY(%(allowed_systems)s::text[])))
                AND (%(allowed_systems)s::text[] IS NULL OR NOT EXISTS (
                    SELECT 1 FROM alerts x JOIN assets xa USING (asset_id)
                    JOIN system_types xs USING (system_type_id)
                    WHERE x.incident_id=i.incident_id AND xs.code<>ALL(%(allowed_systems)s::text[])))
                AND (%(allowed_systems)s::text[] IS NULL OR %(building)s::bigint IS NULL OR NOT EXISTS (
                    SELECT 1 FROM alerts x JOIN assets xa USING (asset_id)
                    JOIN locations xl ON xl.location_id=xa.location_id
                    WHERE x.incident_id=i.incident_id AND xl.building_id<>%(building)s))"""


def incident_kpi_systems(allowed_systems, system_code):
    """The systems the incident KPI is narrowed to: the caller's, or just the selected one when both are given."""
    return (allowed_systems if allowed_systems is None or system_code is None
            else tuple(code for code in allowed_systems if code == system_code))


def incident_scope_params(building_id, allowed_systems) -> dict:
    return {"building": building_id, "allowed_systems": _systems(allowed_systems)}


def open_incident_counts(c, *, building_id, allowed_systems) -> dict[str, int]:
    """{"open", "critical"}: incidents not resolved (open or acknowledged), and those of severity critical."""
    row = _reader(c).execute("""SELECT count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved') AS open_n,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved' AND i.severity='critical') AS crit_n
              FROM incidents i JOIN locations il USING (location_id)
              WHERE """ + INCIDENT_SCOPE_SQL, incident_scope_params(building_id, allowed_systems)).fetchone()
    return {"open": int(row["open_n"]), "critical": int(row["crit_n"])}


def open_incident_rows(c, *, building_id, allowed_systems, limit: int = 6) -> list[dict]:
    """The open incidents the counts above count, most severe first, with their alert ids."""
    return _rows(c, """SELECT i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts,
               COALESCE(array_agg(a.alert_id ORDER BY a.first_ts), ARRAY[]::bigint[]) AS alert_ids
        FROM incidents i JOIN locations il USING (location_id)
        LEFT JOIN alerts a ON a.incident_id = i.incident_id
        WHERE i.status <> 'resolved' AND """ + INCIDENT_SCOPE_SQL + """
        GROUP BY i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts
        ORDER BY CASE i.severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, i.first_ts DESC
        LIMIT %(limit)s""", {**incident_scope_params(building_id, allowed_systems), "limit": limit})


# ---------------------------------------------------------------- alerts
ALERT_SQL = """
    SELECT al.alert_id AS id, al.rule_id, al.detection_method, al.severity, al.status, al.title, al.summary,
           al.first_ts, al.last_ts, al.detected_ts, al.incident_id, al.asset_id,
           a.name AS asset_name, st.code AS system, l.name AS zone
    FROM alerts al JOIN assets a USING (asset_id) JOIN system_types st USING (system_type_id)
    JOIN locations l USING (location_id)"""

# The one alert-record filter (tables: alerts al, assets a, system_types st). The Alerts API list and Chat both use it;
# every parameter is optional (NULL = no filter), so the API's own filters behave exactly as before.
ALERT_RECORD_WHERE = """WHERE (%(sev)s::text IS NULL OR al.severity = %(sev)s::text)
                 AND (%(sys)s::text IS NULL OR st.code = %(sys)s::text)
                 AND (%(st)s::text IS NULL OR al.status = %(st)s::text)
                 AND (%(statuses)s::text[] IS NULL OR al.status = ANY(%(statuses)s::text[]))
                 AND (%(allowed_systems)s::text[] IS NULL OR st.code = ANY(%(allowed_systems)s::text[]))
                 AND (%(since)s::timestamptz IS NULL OR al.first_ts >= %(since)s::timestamptz)
                 AND (%(until)s::timestamptz IS NULL OR al.first_ts < %(until)s::timestamptz)
                 AND (%(alert_id)s::bigint IS NULL OR al.alert_id = %(alert_id)s::bigint)
                 AND (%(rule)s::text IS NULL OR al.rule_id = %(rule)s::text)
                 AND (%(asset)s::bigint IS NULL OR al.asset_id = %(asset)s::bigint)
                 AND (%(building)s::bigint IS NULL OR EXISTS
                      (SELECT 1 FROM locations lb WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s))"""


def alert_record_params(*, severity=None, system_code=None, status=None, statuses=None, allowed_systems=None,
                        since=None, until=None, alert_id=None, rule_id=None, asset_id=None, building_id=None) -> dict:
    return {"sev": severity, "sys": system_code, "st": status, "statuses": list(statuses) if statuses else None,
            "allowed_systems": _systems(allowed_systems), "since": since, "until": until, "alert_id": alert_id,
            "rule": rule_id, "asset": asset_id, "building": building_id}


def alert_record_page(c, *, limit: int = 0, offset: int = 0, **filters) -> tuple[int, list[dict]]:
    """(total, newest-first rows) of the ``alerts`` table under the shared filter. ``limit=0`` = the total only."""
    params = alert_record_params(**filters)
    total = _reader(c).execute("SELECT count(*) AS n FROM alerts al JOIN assets a USING (asset_id) "
                      "JOIN system_types st USING (system_type_id) " + ALERT_RECORD_WHERE, params).fetchone()["n"]
    if limit <= 0:
        return int(total), []
    rows = _rows(c, ALERT_SQL + f" {ALERT_RECORD_WHERE} ORDER BY al.first_ts DESC, al.alert_id DESC "
                 "LIMIT %(limit)s OFFSET %(offset)s", {**params, "limit": limit, "offset": offset})
    return int(total), rows


# The one meaning of "active" for an alert record (the Alert Center, Chat's "open alerts" and the Open critical alerts KPI).
ACTIVE_ALERT_STATUSES = ("open", "acknowledged")


def open_critical_alert_count(c, *, building_id, system_code, allowed_systems) -> int:
    """The Dashboard KPI ``open_critical_alerts``: rows of ``alerts`` with severity critical and an active status
    (open or acknowledged), under the same building / system / allowed-system filter as the Alerts list. It is a state
    count, so it has no time window (like ``open_incidents``). ``alert_record_page`` holds the only SQL."""
    total, _ = alert_record_page(c, limit=0, severity="critical", statuses=ACTIVE_ALERT_STATUSES, system_code=system_code,
                                 allowed_systems=allowed_systems, building_id=building_id)
    return total


def alert_event_counts(c, *, building_id, system_code, allowed_systems, start, end) -> dict[str, int]:
    """The Dashboard KPIs ``alerts_raised`` and ``critical_alerts`` (event_records, severity warning/critical and critical,
    start <= ts < end). ``dashboard_core._alert_counts`` is the only SQL; several allowed systems are summed."""
    if system_code is not None:
        systems = [system_code]
    else:
        systems = [None] if allowed_systems is None else list(allowed_systems)
    total = {"alerts_raised": 0, "critical_alerts": 0}
    for system in systems:
        part = dc._alert_counts(_reader(c), {"system": system, "building": building_id, "start": start, "end": end})
        total["alerts_raised"] += part["alerts_raised"]
        total["critical_alerts"] += part["critical_alerts"]
    return total


# ---------------------------------------------------------------- cameras
def camera_status(c, *, building_id, allowed_systems) -> dict[str, Any]:
    """Camera state from the newest camera_offline / camera_online event of each camera (Dashboard fault-state rule).

    ``{"as_of": newest status event time or None, "offline": [rows], "online": n, "unknown": [names]}``; a CCTV camera with
    no status event is ``unknown`` (neither online nor offline). Raises ``dashboard_core.NoDataError`` on an empty database.
    """
    c = _reader(c)
    _, end, _ = overview_window(c, 1)
    rows = _rows(c, dc.SCOPE_CTE + dc.fault_pairs_cte(CAMERA_PAIR) + dc.LATEST_FAULT_STATE_CTE + """
        SELECT s.asset_id, s.name AS asset_name, s.location_name, lfs.event_type, lfs.ts
        FROM scope s LEFT JOIN latest_fault_state lfs ON lfs.asset_id = s.asset_id
        WHERE (%(allowed_systems)s::text[] IS NULL OR s.system_type = ANY(%(allowed_systems)s::text[]))
          AND (lfs.asset_id IS NOT NULL OR s.system_type = %(camera_system)s)
        ORDER BY s.name""", {"system": None, "building": building_id, "end": end,
                             "allowed_systems": _systems(allowed_systems), "camera_system": CAMERA_SYSTEM})
    seen = [r["ts"] for r in rows if r["ts"] is not None]
    return {"as_of": max(seen) if seen else None,
            "offline": [r for r in rows if r["event_type"] == CAMERA_PAIR[0][0]],
            "online": sum(1 for r in rows if r["event_type"] == CAMERA_PAIR[0][1]),
            "unknown": [r["asset_name"] for r in rows if r["event_type"] is None]}


# ---------------------------------------------------------------- readings
def latest_metric_reading(c, metric_name: str, needle: str, *, building_id, allowed_systems):
    """``(row, status)``, status ``ok`` / ``no_data`` / ``no_target``: the newest valid reading of ``metric_name`` for the
    asset or zone whose name contains ``needle``, inside the building/system scope. Row: asset_name, location_name,
    metric_name, ts, value, unit (the metric catalogue's)."""
    needle = (needle or "").strip()
    if not needle:
        return None, "no_target"
    scope = _rows(c, dc.SCOPE_CTE + """SELECT asset_id, name, location_name FROM scope
        WHERE (%(allowed_systems)s::text[] IS NULL OR system_type = ANY(%(allowed_systems)s::text[]))
        ORDER BY name""", {"system": None, "building": building_id, "allowed_systems": _systems(allowed_systems)})
    needle_l = needle.lower()
    asset_name = next((r["name"] for r in scope if needle_l in r["name"].lower()), None)
    location_name = next((r["location_name"] for r in sorted(scope, key=lambda r: r["location_name"])
                          if needle_l in r["location_name"].lower()), None)
    if location_name and (asset_name or "").lower() != needle_l:
        asset_name = None              # "server room" means the room, not the "Server Room Reader" asset
    if asset_name:
        ids = [r["asset_id"] for r in scope if r["name"] == asset_name]
    elif location_name:
        ids = [r["asset_id"] for r in scope if r["location_name"] == location_name]
    else:
        return None, "no_data"
    rows = _rows(c, """SELECT a.name AS asset_name, l.name AS location_name, mt.name AS metric_name, mt.unit, t.ts, t.value,
               st.code AS system
        FROM v_telemetry_valid t
        JOIN metric_types mt ON mt.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        JOIN system_types st ON st.system_type_id = a.system_type_id
        WHERE mt.name = %(metric)s AND t.asset_id = ANY(%(ids)s::bigint[])
        ORDER BY t.ts DESC, t.telemetry_id DESC LIMIT 1""", {"metric": metric_name, "ids": ids})
    return (rows[0], "ok") if rows else (None, "no_data")


def latest_crac_temperature(c, *, building_id, allowed_systems) -> list[dict]:
    """The newest valid temperature of an HVAC asset named like 'crac' (0 or 1 row; asset_id, asset_name, zone, ts, value)."""
    return _rows(c, """SELECT a.asset_id, a.name AS asset_name, l.name AS zone, st.code AS system,
               m.name AS metric_name, m.unit, t.ts, t.value
        FROM v_telemetry_valid t
        JOIN metric_types m ON m.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        JOIN system_types st ON st.system_type_id = a.system_type_id
        WHERE st.code = 'HVAC' AND a.name ILIKE '%%crac%%' AND m.name = 'temperature'
          AND (%(building)s::bigint IS NULL OR l.building_id = %(building)s::bigint)
          AND (%(allowed_systems)s::text[] IS NULL OR st.code = ANY(%(allowed_systems)s::text[]))
        ORDER BY t.ts DESC, t.telemetry_id DESC LIMIT 1""",
                 {"building": building_id, "allowed_systems": _systems(allowed_systems)})


def name_lexicon(c) -> list[str]:
    """Every asset name and location (zone) name stored, whatever the caller's scope. Used ONLY inside the Chat grounding
    verifier as an internal detection list (is a reply naming an asset it was not given?); never returned to a user."""
    rows = _rows(c, "SELECT name FROM assets UNION SELECT name FROM locations")
    return sorted({str(r["name"]).strip() for r in rows if r.get("name") and str(r["name"]).strip()})
