"""In-process A_DB call point for database capabilities used by app functions."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import logging
import math

from app.adapters.database import db_adapter
from app.config.reference_data import SYSTEM_CODES
from app.domain.analytics.equipment_health import FAULT_RECOVERY_PAIRS, NOT_COUNTED_EVENTS
from app.repositories import dashboard_core_pg as dashboard_core
from app.repositories.alert_queries_pg import ALERT_SQL
from app.repositories.equipment_health_pg import EquipmentHealthData, fetch as fetch_equipment_health

_SYSTEM_TO_UI = {"HVAC": "HVAC", "NETWORKING": "NETWORK", "ACCESS_CONTROL": "ACCESS",
                 "CCTV": "CCTV", "FIRE_ALARM": "FIRE_ALARM"}
LOGGER = logging.getLogger("database_api")


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _dashboard_building_id(conn, building_code):
    if not building_code:
        return None
    row = conn.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,)).fetchone()
    if row is None:
        raise dashboard_core.DashboardError(f"Unknown building_code: {building_code}.")
    return row["building_id"]


@db_adapter.guard
def get_building_id(building_code: str) -> int | None:
    """Resolve a building code for scoped in-process APIs; keep SQL inside A_DB."""
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
            row = cur.fetchone()
        return None if row is None else int(row["building_id"])


@db_adapter.guard
def get_building_codes(building_ids: tuple[int, ...] | frozenset[int]) -> list[str]:
    """Resolve only the caller's authorized building IDs for scoped feature APIs."""
    if not building_ids:
        return []
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT building_code FROM buildings WHERE building_id = ANY(%s) ORDER BY building_code",
                        (list(building_ids),))
            return [row["building_code"] for row in cur.fetchall()]


@db_adapter.guard
def get_dashboard_filter_options() -> tuple[dict, list[dict]]:
    """Return dashboard filter choices and building/system pairs for RBAC filtering."""
    with closing(dashboard_core.open_readonly()) as conn:
        options = dashboard_core.get_filter_options(conn)
        pairs = conn.execute("""SELECT DISTINCT l.building_id, st.code AS system_code
                                  FROM assets a JOIN locations l USING(location_id)
                                  JOIN system_types st USING(system_type_id)""").fetchall()
        return options, pairs


@db_adapter.guard
def get_dashboard_summary(*, system_type: str | None = None, building_id: int | None = None,
                          start_time: str | None = None, end_time: str | None = None) -> dict:
    """Return the validated legacy dashboard summary through the A_DB call point."""
    with closing(dashboard_core.open_readonly()) as conn:
        return dashboard_core.get_dashboard_summary(
            conn, system_type=system_type, building_id=building_id,
            start_time=start_time, end_time=end_time)


@db_adapter.guard
def get_chat_critical_alerts(hours: int) -> dict:
    """Return the dashboard-aligned critical-alert count and its data window for chat."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        counts = dashboard_core._alert_counts(
            conn, {"system": None, "building": None, "start": start, "end": end})
        return {"start": start, "end": end, "last": last,
                "critical_alerts": counts["critical_alerts"]}


@db_adapter.guard
def get_chat_repair_priorities() -> list[dict]:
    """Return the six highest-priority open incidents used by the fixed chat answer."""
    with closing(dashboard_core.open_readonly()) as conn:
        return conn.execute("""SELECT i.incident_id, i.title, i.severity, i.status, l.name AS zone, i.last_ts
                                FROM incidents i JOIN locations l ON l.location_id = i.location_id
                                WHERE i.status <> 'resolved'
                                ORDER BY CASE i.severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                                         CASE i.status WHEN 'open' THEN 0 ELSE 1 END, i.last_ts DESC
                                LIMIT 6""").fetchall()


@db_adapter.guard
def get_chat_energy_comparison(hours: int) -> dict:
    """Return raw current/previous power aggregates and their data window for chat."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        previous_start = start - timedelta(hours=hours)
        row = conn.execute("""SELECT avg(tr.value) FILTER (WHERE tr.ts >= %(start)s AND tr.ts < %(end)s) AS cur_avg,
                                    count(*) FILTER (WHERE tr.ts >= %(start)s AND tr.ts < %(end)s) AS cur_n,
                                    avg(tr.value) FILTER (WHERE tr.ts >= %(pstart)s AND tr.ts < %(start)s) AS prev_avg,
                                    count(*) FILTER (WHERE tr.ts >= %(pstart)s AND tr.ts < %(start)s) AS prev_n
                               FROM v_telemetry_valid tr JOIN metric_types m ON m.metric_id = tr.metric_id
                               WHERE m.name = 'power_kw' AND tr.ts >= %(pstart)s AND tr.ts < %(end)s""",
                             {"start": start, "end": end, "pstart": previous_start}).fetchone()
        return {**row, "start": start, "end": end, "previous_start": previous_start, "last": last}


@db_adapter.guard
def get_chat_cctv_status(hours: int) -> dict:
    """Return CCTV reporting/offline rows and their data window for the fixed chat answer."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        rows = conn.execute("""WITH cams AS (
                                    SELECT a.asset_id, a.name FROM assets a
                                    JOIN system_types st ON st.system_type_id = a.system_type_id
                                    WHERE st.code = 'CCTV'),
                                  rep AS (
                                    SELECT asset_id FROM v_telemetry_valid WHERE ts >= %(start)s AND ts < %(end)s
                                    UNION
                                    SELECT er.asset_id FROM event_records er
                                    JOIN event_types et ON et.event_type_id = er.event_type_id
                                    WHERE et.name = 'heartbeat' AND er.ts >= %(start)s AND er.ts < %(end)s),
                                  lastev AS (
                                    SELECT DISTINCT ON (er.asset_id) er.asset_id, et.name AS ev
                                    FROM event_records er JOIN event_types et ON et.event_type_id = er.event_type_id
                                    WHERE et.name IN ('camera_offline', 'camera_online') AND er.ts < %(end)s
                                    ORDER BY er.asset_id, er.ts DESC)
                                SELECT c.name, (r.asset_id IS NOT NULL) AS reporting,
                                       COALESCE(l.ev = 'camera_offline', false) AS offline
                                FROM cams c LEFT JOIN rep r ON r.asset_id = c.asset_id
                                LEFT JOIN lastev l ON l.asset_id = c.asset_id
                                ORDER BY c.name""", {"start": start, "end": end}).fetchall()
        return {"rows": rows, "start": start, "end": end, "last": last}


def _chat_conditions(conn, end: datetime, system_code: str | None = None) -> list[dict]:
    pair_values = ", ".join(f"('{fault}', '{recovery}')" for fault, recovery in FAULT_RECOVERY_PAIRS)
    try:
        return conn.execute(f"""WITH pairs(fault, recov) AS (VALUES {pair_values}),
                              latest AS (
                                SELECT DISTINCT ON (er.asset_id, p.fault) er.asset_id, p.fault, et.name AS ev, er.ts
                                FROM event_records er JOIN event_types et ON et.event_type_id = er.event_type_id
                                JOIN pairs p ON et.name = p.fault OR et.name = p.recov
                                WHERE er.ts < %(end)s
                                ORDER BY er.asset_id, p.fault, er.ts DESC)
                            SELECT a.name AS asset, st.code AS system, l.fault, (l.ev = l.fault) AS active, l.ts
                            FROM latest l JOIN assets a ON a.asset_id = l.asset_id
                            JOIN system_types st ON st.system_type_id = a.system_type_id
                            WHERE (%(code)s::text IS NULL OR st.code = %(code)s::text)
                            ORDER BY (l.ev = l.fault) DESC, l.ts DESC""",
                              {"end": end, "code": system_code}).fetchall()
    except Exception:
        # Previously this optional enrichment was best effort: status and event
        # answers remained available when latest fault-state details were not.
        LOGGER.exception("Could not fetch optional chat fault-condition details")
        try:
            conn.rollback()
        except Exception:
            pass
        return None


@db_adapter.guard
def get_chat_conditions(end: datetime, system_code: str | None = None) -> list[dict] | None:
    """Compatibility read for parity tooling; application feature code uses the typed fact APIs below."""
    with closing(dashboard_core.open_readonly()) as conn:
        return _chat_conditions(conn, end, system_code)


@db_adapter.guard
def get_chat_building_status(hours: int) -> dict:
    """Return dashboard-aligned system counts, incident counts and latest fault states for chat."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        systems = {}
        for code in SYSTEM_CODES:
            params = {"system": code, "building": None, "start": start, "end": end}
            systems[code] = {"assets": dashboard_core._monitored_assets(conn, params),
                             "counts": dashboard_core._asset_status_counts(conn, params)}
        incidents = conn.execute("""SELECT count(*) FILTER (WHERE status <> 'resolved') AS open_n,
                                           count(*) FILTER (WHERE status <> 'resolved' AND severity = 'critical') AS crit_n
                                    FROM incidents""").fetchone()
        conditions = _chat_conditions(conn, end)
        return {"systems": systems, "incidents": incidents, "conditions": conditions,
                "start": start, "end": end, "last": last}


@db_adapter.guard
def get_chat_recent_faults(hours: int) -> dict:
    """Return the eight most recent warning/critical events with recovery state for chat."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        rows = conn.execute("""SELECT er.ts, er.severity, et.name AS event_type, a.name AS asset,
                                     st.code AS system, l.name AS zone,
                                     CASE WHEN et.name IN ('hvac_fault', 'fire_alarm_triggered',
                                                           'link_down', 'camera_offline') THEN
                                       CASE WHEN EXISTS (
                                         SELECT 1 FROM event_records r2
                                         JOIN event_types t2 ON t2.event_type_id = r2.event_type_id
                                         WHERE r2.asset_id = er.asset_id AND r2.ts > er.ts AND r2.ts < %(end)s
                                           AND t2.name = CASE et.name WHEN 'hvac_fault' THEN 'hvac_recovered'
                                             WHEN 'fire_alarm_triggered' THEN 'alarm_cleared'
                                             WHEN 'link_down' THEN 'link_up' ELSE 'camera_online' END)
                                         THEN 'recovered' ELSE 'active' END
                                       ELSE 'historical' END AS state
                                FROM event_records er JOIN event_types et ON et.event_type_id = er.event_type_id
                                JOIN assets a ON a.asset_id = er.asset_id
                                JOIN system_types st ON st.system_type_id = a.system_type_id
                                JOIN locations l ON l.location_id = a.location_id
                                WHERE er.ts >= %(start)s AND er.ts < %(end)s
                                  AND er.severity IN ('warning', 'critical') AND et.name <> 'heartbeat'
                                ORDER BY er.ts DESC LIMIT 8""", {"start": start, "end": end}).fetchall()
        return {"rows": rows, "start": start, "end": end, "last": last}


@db_adapter.guard
def get_chat_system_status(hours: int, system_code: str) -> dict:
    """Return one system's dashboard counts, recent events, incidents and latest fault states for chat."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    if system_code not in SYSTEM_CODES:
        raise dashboard_core.DashboardError(f"Unknown system_type: {system_code}.")
    with closing(dashboard_core.open_readonly()) as conn:
        _, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        params = {"system": system_code, "building": None, "start": start, "end": end}
        assets = dashboard_core._monitored_assets(conn, params)
        counts = dashboard_core._asset_status_counts(conn, params)
        events = conn.execute("""SELECT et.name AS event_type, er.severity, count(*) AS n, max(er.ts) AS last_ts
                                  FROM event_records er JOIN event_types et ON et.event_type_id = er.event_type_id
                                  JOIN assets a ON a.asset_id = er.asset_id
                                  JOIN system_types st ON st.system_type_id = a.system_type_id
                                  WHERE st.code = %(system)s AND et.name <> 'heartbeat'
                                    AND er.ts >= %(start)s AND er.ts < %(end)s
                                  GROUP BY et.name, er.severity ORDER BY n DESC, et.name LIMIT 8""",
                               {"system": system_code, "start": start, "end": end}).fetchall()
        incidents = conn.execute("""SELECT DISTINCT i.incident_id, i.title, i.severity, i.status, i.last_ts
                                     FROM incidents i JOIN alerts al ON al.incident_id = i.incident_id
                                     JOIN assets a ON a.asset_id = al.asset_id
                                     JOIN system_types st ON st.system_type_id = a.system_type_id
                                     WHERE st.code = %(system)s AND i.status <> 'resolved'
                                     ORDER BY i.last_ts DESC LIMIT 6""", {"system": system_code}).fetchall()
        conditions = _chat_conditions(conn, end, system_code)
        return {"assets": assets, "counts": counts, "events": events, "incidents": incidents,
                "conditions": conditions, "start": start, "end": end, "last": last}


@db_adapter.guard
def get_dashboard_overview(hours: int, system_code: str | None, building_code: str | None,
                          allowed_systems: tuple[str, ...] | None = None) -> dict:
    """Return dashboard overview data from the PostgreSQL dashboard repository."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        first, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        building_id = _dashboard_building_id(conn, building_code)
        systems = []
        for sys_code in SYSTEM_CODES:
            if allowed_systems is not None and sys_code not in allowed_systems:
                continue
            params = {"system": sys_code, "building": building_id, "start": start, "end": end}
            n = dashboard_core._monitored_assets(conn, params)
            counts = dashboard_core._asset_status_counts(conn, params)
            if n == 0 or counts["unknown"] == n:
                status = "UNKNOWN"
            elif counts["critical"]:
                status = "CRITICAL"
            elif counts["warning"] or counts["no_data"] or counts["unknown"]:
                status = "WARNING"
            else:
                status = "OK"
            systems.append({"type": _SYSTEM_TO_UI[sys_code], "status": status, "assets": n,
                            "ok": counts["normal"], "warning": counts["warning"],
                            "critical": counts["critical"], "no_data": counts["no_data"],
                            "unknown": counts["unknown"]})

        summary = dashboard_core.get_dashboard_summary(conn, system_type=system_code,
            start_time=dashboard_core.format_ts(start), end_time=dashboard_core.format_ts(end),
            building_id=building_id)
        kpis, definitions = summary["kpis"], dashboard_core.KPI_DEFINITIONS
        status_counts = kpis["healthy_assets_pct"]["status_counts"]

        def card(key, sub=None):
            return {"key": key, "label": definitions[key]["name"], "value": kpis[key]["value"],
                    "unit": definitions[key]["unit"], "definition": definitions[key]["definition"], "sub": sub}

        cards = [card("monitored_assets"),
                 card("healthy_assets_pct", f"{status_counts['normal']} normal, {status_counts['warning']} warning, "
                      f"{status_counts['critical']} critical, {status_counts['no_data']} no data, "
                      f"{status_counts['unknown']} unknown"),
                 card("alerts_raised", "warning and critical events"), card("critical_alerts"),
                 card("alert_rate_per_hour"), card("avg_zone_temp"), card("avg_packet_loss"),
                 card("heartbeat_compliance", f"{kpis['heartbeat_compliance']['received']} of "
                      f"{kpis['heartbeat_compliance']['expected']} expected")]
        incidents = conn.execute("""SELECT count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved') AS open_n,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved' AND i.severity='critical') AS crit_n
              FROM incidents i JOIN locations il USING (location_id)
              WHERE (%(building)s::bigint IS NULL OR il.building_id=%(building)s)
                AND (%(allowed_systems)s::text[] IS NULL OR EXISTS (
                    SELECT 1 FROM alerts ial JOIN assets ia USING (asset_id)
                    JOIN system_types ist USING (system_type_id)
                    WHERE ial.incident_id=i.incident_id AND ist.code=ANY(%(allowed_systems)s::text[])))""",
              {"building": building_id, "allowed_systems": list(allowed_systems)
               if allowed_systems is not None else None}).fetchone()
        cards.append({"key": "open_incidents", "label": "Open incidents", "value": incidents["open_n"],
            "unit": "incidents", "sub": f"{incidents['crit_n']} critical",
            "definition": "Incidents that are not resolved (open or acknowledged), whatever the selected window or "
                          "system. An incident groups related alerts."})
        incident_rows = conn.execute("""SELECT a.asset_id, a.name AS asset_name, st.code AS system,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status = 'resolved') AS resolved,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status IN ('open','acknowledged') AND i.severity='warning') AS warning,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status IN ('open','acknowledged') AND i.severity='critical') AS critical,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status IN ('open','acknowledged') AND i.severity='info') AS info
              FROM incidents i JOIN alerts al ON al.incident_id=i.incident_id
              JOIN assets a ON a.asset_id=al.asset_id JOIN system_types st ON st.system_type_id=a.system_type_id
              JOIN locations il ON il.location_id=i.location_id
              WHERE (%(system)s::text IS NULL OR st.code=%(system)s::text)
                AND (%(allowed_systems)s::text[] IS NULL OR st.code=ANY(%(allowed_systems)s::text[]))
                AND (%(building)s::bigint IS NULL OR il.building_id=%(building)s::bigint)
              GROUP BY a.asset_id,a.name,st.code HAVING count(DISTINCT i.incident_id)>0 ORDER BY st.code,a.name""",
              {"system": system_code, "building": building_id,
               "allowed_systems": list(allowed_systems) if allowed_systems is not None else None}).fetchall()
        bars = [{"asset_id": row["asset_id"], "asset_name": row["asset_name"],
                 "system_type": _SYSTEM_TO_UI[row["system"]], "resolved": int(row["resolved"]),
                 "warning": int(row["warning"]), "critical": int(row["critical"]), "info": int(row["info"])}
                for row in incident_rows]
    return {"window": {"from": _iso(start), "to": _iso(last), "hours": hours, "as_of": _iso(last),
                        "reference": "latest stored record"}, "systems": systems, "kpis": cards,
            "incident_bars": bars}


@db_adapter.guard
def get_dashboard_trends(hours: int, system_code: str | None, building_code: str | None,
                         allowed_systems: tuple[str, ...] | None = None) -> dict:
    """Return dashboard trend series from the PostgreSQL dashboard repository."""
    if not 1 <= hours <= 168:
        raise dashboard_core.DashboardError("hours must be between 1 and 168.")
    with closing(dashboard_core.open_readonly()) as conn:
        first, last = dashboard_core._data_extent(conn)
        start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
        building_id = _dashboard_building_id(conn, building_code)
        size = max(15, math.ceil(hours * 60 / 24 / 15) * 15)
        n_buckets = math.ceil(hours * 60 / size)
        buckets = [start + timedelta(minutes=size * index) for index in range(n_buckets)]
        params = {"start": start, "end": end, "size": size * 60.0, "system": system_code,
                  "building": building_id, "allowed_systems": list(allowed_systems)
                  if allowed_systems is not None else None}
        def allowed(code: str) -> bool:
            return allowed_systems is None or code in allowed_systems

        idx = "floor(extract(epoch FROM (x.ts - %(start)s)) / %(size)s)::int"
        events = conn.execute(f"""SELECT {idx} AS b, st.code AS system, count(*) AS n
            FROM event_records x JOIN event_types et USING (event_type_id) JOIN assets a USING (asset_id)
            JOIN system_types st USING (system_type_id)
            WHERE x.ts >= %(start)s AND x.ts < %(end)s AND et.name <> ALL(%(skip)s)
              AND (%(system)s::text IS NULL OR st.code=%(system)s::text)
              AND (%(allowed_systems)s::text[] IS NULL OR st.code = ANY(%(allowed_systems)s::text[]))
              AND (%(building)s::bigint IS NULL OR EXISTS (SELECT 1 FROM locations lb
                   WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s)) GROUP BY 1,2""",
            dict(params, skip=list(NOT_COUNTED_EVENTS))).fetchall()
        by_system = {_SYSTEM_TO_UI[code]: [0] * n_buckets for code in SYSTEM_CODES
                     if system_code in (None, code)
                     and (allowed_systems is None or code in allowed_systems)}
        for row in events:
            if 0 <= row["b"] < n_buckets:
                by_system[_SYSTEM_TO_UI[row["system"]]][row["b"]] += row["n"]

        def series(metric, target_system):
            rows = conn.execute(f"""SELECT {idx} AS b, avg(x.value) AS avg_v, max(x.value) AS max_v
                FROM v_telemetry_valid x JOIN metric_types m USING (metric_id) JOIN assets a USING (asset_id)
                JOIN system_types st USING (system_type_id)
                WHERE x.ts >= %(start)s AND x.ts < %(end)s AND m.name=%(metric)s AND st.code=%(sc)s
                  AND (%(building)s::bigint IS NULL OR EXISTS (SELECT 1 FROM locations lb
                       WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s)) GROUP BY 1""",
                dict(params, metric=metric, sc=target_system)).fetchall()
            avg, maximum = [None] * n_buckets, [None] * n_buckets
            for row in rows:
                if 0 <= row["b"] < n_buckets:
                    avg[row["b"]], maximum[row["b"]] = _round(row["avg_v"]), _round(row["max_v"])
            return avg, maximum

        hvac_avg, _ = series("temperature", "HVAC") if allowed("HVAC") else ([None] * n_buckets, None)
        if allowed("NETWORKING"):
            bandwidth_avg, bandwidth_peak = series("bandwidth_util", "NETWORKING")
        else:
            bandwidth_avg, bandwidth_peak = [None] * n_buckets, [None] * n_buckets
        access_denied = None
        if allowed("ACCESS_CONTROL"):
            access_denied = [0] * n_buckets
            denied_rows = conn.execute(f"""SELECT {idx} AS b,count(*) AS n FROM event_records x
                JOIN event_types et USING (event_type_id) JOIN assets a USING (asset_id)
                JOIN system_types st USING (system_type_id)
                WHERE x.ts >= %(start)s AND x.ts < %(end)s AND et.name='access_denied'
                  AND st.code='ACCESS_CONTROL'
                  AND (%(building)s::bigint IS NULL OR EXISTS (SELECT 1 FROM locations lb
                       WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s)) GROUP BY 1""", params)
            for row in denied_rows:
                if 0 <= row["b"] < n_buckets:
                    access_denied[row["b"]] = row["n"]
        top_rows = conn.execute("""SELECT a.name,count(*) AS n FROM event_records x
            JOIN event_types et USING (event_type_id) JOIN assets a USING (asset_id)
            JOIN system_types st USING (system_type_id)
            WHERE x.ts >= %(start)s AND x.ts < %(end)s AND et.name <> ALL(%(skip)s)
              AND (%(system)s::text IS NULL OR st.code=%(system)s::text)
              AND (%(allowed_systems)s::text[] IS NULL OR st.code = ANY(%(allowed_systems)s::text[]))
              AND (%(building)s::bigint IS NULL OR EXISTS (SELECT 1 FROM locations lb
                   WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s))
            GROUP BY a.asset_id,a.name ORDER BY n DESC,a.name LIMIT 10""",
            dict(params, skip=list(NOT_COUNTED_EVENTS))).fetchall()
        has_granted = (conn.execute("SELECT 1 FROM event_types WHERE name='access_granted'").fetchone()
                       if allowed("ACCESS_CONTROL") else None)
    return {"window": {"from": _iso(start), "to": _iso(last), "hours": hours}, "bucket_minutes": size,
            "buckets": [_iso(bucket) for bucket in buckets], "events_by_system": by_system,
            "hvac_avg_temp": hvac_avg, "bandwidth_avg": bandwidth_avg, "bandwidth_peak": bandwidth_peak,
            "bandwidth_unit": "%", "access_granted": None if not has_granted else [None] * n_buckets,
            "access_denied": access_denied,
            "top_assets": {"labels": [row["name"] for row in top_rows],
                           "values": [row["n"] for row in top_rows]}}


def _round(value, digits=2):
    return None if value is None else round(float(value), digits)


@db_adapter.guard
def check_ready() -> bool:
    """Return True when PostgreSQL accepts a short, bounded readiness query.

    Connection details, driver selection, and database exceptions stay behind
    the A_DB boundary. HTTP callers decide how to translate the result to HTTP.
    """
    with closing(db_adapter.connect(connect_timeout=3)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    return True


@db_adapter.guard
def get_latest_alert_cursor() -> int:
    """Return the latest persisted alert ID for alert-stream replay."""
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(alert_id), 0) AS latest_event_id FROM alerts")
            row = cur.fetchone()
    return int(row["latest_event_id"])


@db_adapter.guard
def get_alerts_after(after_id: int, limit: int | None = None) -> list[dict]:
    """Fetch persisted alerts oldest-first after ``after_id``, optionally bounded by ``limit``."""
    query = ALERT_SQL + " WHERE al.alert_id > %s ORDER BY al.alert_id ASC"
    params: tuple[int, ...] = (after_id,)
    if limit is not None:
        query += " LIMIT %s"
        params += (limit,)
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall()


@db_adapter.guard
def get_alert_scope_map(alert_ids: list[int]) -> dict[int, dict[str, str | int]]:
    """Return the stored building/system scope for alert IDs used by live delivery."""
    if not alert_ids:
        return {}
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT al.alert_id,l.building_id,st.code AS system_code
                             FROM alerts al JOIN assets a USING(asset_id)
                             JOIN system_types st USING(system_type_id)
                             JOIN locations l USING(location_id)
                            WHERE al.alert_id=ANY(%s)""", (alert_ids,))
            rows = cur.fetchall()
    return {row["alert_id"]: {"building_id": row["building_id"], "system_code": row["system_code"]}
            for row in rows}


@db_adapter.guard
def get_alert_detail(alert_id: int) -> dict | None:
    """Fetch one alert and its stored explanation evidence, or None when absent."""
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute(ALERT_SQL + " WHERE al.alert_id = %s", (alert_id,))
            alert = cur.fetchone()
            if alert is None:
                return None
            cur.execute(
                "SELECT evidence, explanation, explanation_source FROM alerts WHERE alert_id = %s",
                (alert_id,),
            )
            evidence = cur.fetchone()
    return {**alert, **evidence}


@db_adapter.guard
def get_alert_page(limit: int, offset: int, severity: str | None = None,
                   system_code: str | None = None, status: str | None = None,
                   building_code: str | None = None) -> tuple[int, list[dict]] | None:
    """Fetch a filtered, newest-first alert page and total using one read connection.

    Return None when a requested building code does not exist.
    """
    where = """WHERE (%(sev)s::text IS NULL OR al.severity = %(sev)s::text)
                 AND (%(sys)s::text IS NULL OR st.code = %(sys)s::text)
                 AND (%(st)s::text IS NULL OR al.status = %(st)s::text)
                 AND (%(building)s::bigint IS NULL OR EXISTS
                      (SELECT 1 FROM locations lb WHERE lb.location_id=a.location_id AND lb.building_id=%(building)s))"""
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            building_id = None
            if building_code:
                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
                building = cur.fetchone()
                if building is None:
                    return None
                building_id = building["building_id"]

            params = {"sev": severity, "sys": system_code, "st": status, "building": building_id,
                      "limit": limit, "offset": offset}
            cur.execute(f"""SELECT count(*) AS n FROM alerts al JOIN assets a USING (asset_id)
                            JOIN system_types st USING (system_type_id) {where}""", params)
            total = cur.fetchone()["n"]
            cur.execute(ALERT_SQL + f" {where} ORDER BY al.first_ts DESC, al.alert_id DESC "
                        "LIMIT %(limit)s OFFSET %(offset)s", params)
            rows = cur.fetchall()
    return total, rows


@db_adapter.guard
def get_source_liveness_page(building_code: str | None, source_code: str | None,
                             state: str | None, limit: int, offset: int,
                             validate_building: bool = False) -> tuple[dict, int, list[dict]] | None:
    """Fetch the source-liveness snapshot and page on one connection.

    Return None when an explicitly selected building code does not exist.
    """
    filters = []
    params = []
    if building_code is not None:
        filters.append("b.building_code=%s")
        params.append(building_code)
    if source_code is not None:
        filters.append("ds.source_code=%s")
        params.append(source_code)
    if state is not None:
        filters.append("s.state=%s")
        params.append(state)
    where = " AND ".join(filters) if filters else "TRUE"
    joins = """FROM source_liveness_current s
               JOIN data_sources ds USING(source_id)
               JOIN buildings b USING(building_id)"""

    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            if validate_building:
                cur.execute("SELECT 1 FROM buildings WHERE building_code=%s", (building_code,))
                if cur.fetchone() is None:
                    return None
            cur.execute(
                """SELECT (SELECT max(evaluated_at) FROM series_freshness_current) AS series_at,
                          (SELECT max(evaluated_at) FROM source_liveness_current) AS source_at"""
            )
            snapshot = cur.fetchone()
            cur.execute(f"SELECT count(*) AS total {joins} WHERE {where}", params)
            total = cur.fetchone()["total"]
            cur.execute(
                f"""SELECT b.building_code,ds.source_code,s.state,s.reason_code,s.reason_message,s.evaluated_at,
                           s.last_received_at,s.age_seconds,s.expected_interval_seconds,
                           s.active_series_count,s.stale_series_count,s.missing_series_count,s.mass_stale,
                           s.last_success_at,s.last_error_at,s.last_error,s.connector_status
                      {joins} WHERE {where}
                     ORDER BY b.building_code,ds.source_code LIMIT %s OFFSET %s""",
                (*params, limit, offset),
            )
            rows = cur.fetchall()
    return snapshot, total, rows


@db_adapter.guard
def get_freshness_page(building_code: str | None, source_code: str | None, asset_code: str | None,
                       metric_code: str | None, state: str | None, limit: int, offset: int,
                       validate_building: bool = False, system_type_code: str | None = None
                       ) -> tuple[dict, int, list[dict], list[dict]] | None:
    """Fetch freshness snapshot metadata, counts, and one filtered page on one connection.

    Return None when an explicitly selected building code does not exist.
    """
    filters = []
    params = []
    for value, column in ((building_code, "b.building_code"), (source_code, "ds.source_code"),
                          (asset_code, "a.asset_code"), (metric_code, "f.metric_code"),
                          (state, "f.freshness"), (system_type_code, "st.code")):
        if value is not None:
            filters.append(f"{column}=%s")
            params.append(value)
    where = " AND ".join(filters) if filters else "TRUE"
    joins = """FROM series_freshness_current f
               JOIN assets a USING(asset_id)
               JOIN system_types st ON st.system_type_id=a.system_type_id
               JOIN locations l USING(location_id)
               JOIN buildings b USING(building_id)
               LEFT JOIN data_sources ds ON ds.source_id=f.source_id
               LEFT JOIN LATERAL (
                   SELECT g.gap_start,g.detected_at,g.expected_interval_seconds,g.opened_in_work_hours,g.cause
                     FROM data_gaps g
                    WHERE g.source_id IS NOT DISTINCT FROM f.source_id AND g.asset_id=f.asset_id
                      AND g.record_kind=f.record_kind AND g.metric_code IS NOT DISTINCT FROM f.metric_code
                      AND g.event_type IS NOT DISTINCT FROM f.event_type AND g.gap_end IS NULL
                    ORDER BY g.detected_at DESC,g.gap_id DESC LIMIT 1
               ) og ON TRUE"""

    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            if validate_building:
                cur.execute("SELECT 1 FROM buildings WHERE building_code=%s", (building_code,))
                if cur.fetchone() is None:
                    return None
            cur.execute(
                """SELECT (SELECT max(evaluated_at) FROM series_freshness_current) AS series_at,
                          (SELECT max(evaluated_at) FROM source_liveness_current) AS source_at"""
            )
            snapshot = cur.fetchone()
            cur.execute(
                f"SELECT count(*) AS total {joins} WHERE a.lifecycle_status='ACTIVE' AND {where}", params
            )
            total = cur.fetchone()["total"]
            cur.execute(
                f"""SELECT f.freshness,count(*) AS count {joins}
                     WHERE a.lifecycle_status='ACTIVE' AND {where} GROUP BY f.freshness""",
                params,
            )
            counts = cur.fetchall()
            cur.execute(
                f"""SELECT b.building_code,ds.source_code,a.asset_code,f.record_kind,f.metric_code,f.event_type,
                           f.freshness,f.last_observed_at,f.last_received_at,f.age_seconds,
                           f.expected_interval_seconds,f.evaluated_at,
                           og.gap_start AS open_gap_start,og.detected_at AS open_gap_detected_at,
                           og.expected_interval_seconds AS open_gap_expected_interval,
                           og.opened_in_work_hours AS open_gap_opened_in_work_hours,og.cause AS open_gap_cause
                      {joins}
                     WHERE a.lifecycle_status='ACTIVE' AND {where}
                     ORDER BY b.building_code NULLS FIRST,ds.source_code NULLS FIRST,a.asset_code,
                              f.record_kind,f.metric_code NULLS FIRST,f.event_type NULLS FIRST
                     LIMIT %s OFFSET %s""",
                (*params, limit, offset),
            )
            rows = cur.fetchall()
    return snapshot, total, counts, rows


@db_adapter.guard
def get_data_gap_page(building_code: str | None, source_code: str | None, asset_code: str | None,
                      cause: str | None, since: datetime | None, status: str,
                      limit: int, offset: int, validate_building: bool = False,
                      system_type_code: str | None = None
                      ) -> tuple[list[dict], int, list[dict]] | None:
    """Fetch a filtered data-gap page, total, and its cause history on one connection.

    Return None when an explicitly selected building code does not exist.
    """
    filters = []
    params = []
    for value, column in ((building_code, "b.building_code"), (source_code, "ds.source_code"),
                          (asset_code, "a.asset_code"), (cause, "g.cause"), (system_type_code, "st.code")):
        if value is not None:
            filters.append(f"{column}=%s")
            params.append(value)
    if since is not None:
        filters.append("g.detected_at >= %s")
        params.append(since)
    if status == "open":
        filters.append("g.gap_end IS NULL")
    elif status == "closed":
        filters.append("g.gap_end IS NOT NULL")
    where = " AND ".join(filters) if filters else "TRUE"
    joins = """FROM data_gaps g JOIN assets a USING(asset_id)
               JOIN system_types st ON st.system_type_id=a.system_type_id
               JOIN locations l USING(location_id) JOIN buildings b ON b.building_id=l.building_id
               LEFT JOIN data_sources ds ON ds.source_id=g.source_id"""

    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            if validate_building:
                cur.execute("SELECT 1 FROM buildings WHERE building_code=%s", (building_code,))
                if cur.fetchone() is None:
                    return None
            cur.execute(
                f"""SELECT g.gap_id,b.building_code,ds.source_code,a.asset_code,g.record_kind,g.metric_code,
                           g.event_type,g.gap_start,g.gap_end,g.detected_at,g.expected_interval_seconds,
                           g.opened_in_work_hours,g.cause,g.cause_updated_at,g.closed_by,g.closed_at,
                           g.last_evaluated_at
                      {joins} WHERE {where}
                     ORDER BY g.detected_at DESC,g.gap_id DESC LIMIT %s OFFSET %s""",
                (*params, limit, offset),
            )
            rows = cur.fetchall()
            cur.execute(f"SELECT count(*) AS total {joins} WHERE {where}", params)
            total = cur.fetchone()["total"]
            ids = [row["gap_id"] for row in rows]
            if ids:
                cur.execute(
                    """SELECT gap_id,old_cause,new_cause,changed_at FROM data_gap_cause_history
                        WHERE gap_id = ANY(%s) ORDER BY gap_id,changed_at,cause_history_id""",
                    (ids,),
                )
                history_rows = cur.fetchall()
            else:
                history_rows = []
    return rows, total, history_rows


@db_adapter.guard
def get_equipment_health_data(*, hours: int, system_codes: tuple[str, ...], building_code: str | None,
                              fault_recovery_pairs: tuple[tuple[str, str], ...],
                              not_counted_events: tuple[str, ...], fault_events: tuple[str, ...]
                              ) -> EquipmentHealthData:
    """Read the database inputs for one equipment-health analytics request."""
    with closing(db_adapter.connect()) as conn:
        with conn.cursor() as cur:
            return fetch_equipment_health(
                cur, hours=hours, system_codes=system_codes, building_code=building_code,
                fault_recovery_pairs=fault_recovery_pairs, not_counted_events=not_counted_events,
                fault_events=fault_events,
            )
