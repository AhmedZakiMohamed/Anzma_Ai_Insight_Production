"""Dashboard KPI reads and stored-alert / freshness reads of the DB box (moved from app/services/database_api.py, step 20 slice 3)."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import logging
import math
from typing import TYPE_CHECKING

from app.boxes.config.api import SYSTEM_CODES
from app.boxes.config.api import NOT_COUNTED_EVENTS
from app.boxes.db.impl import connection, dashboard_core
from app.boxes.db.impl.connection import guard
from app.boxes.db.impl.equipment_health import EquipmentHealthData, fetch as fetch_equipment_health

if TYPE_CHECKING:   # annotations only: db.api imports this module
    from app.boxes.db.api import AlertScope, DataGapPage, FreshnessPage, SourceLivenessPage

DashboardError, NoDataError = dashboard_core.DashboardError, dashboard_core.NoDataError   # the Dashboards box maps these
_SYSTEM_TO_UI = {"HVAC": "HVAC", "NETWORKING": "NETWORK", "ACCESS_CONTROL": "ACCESS",
                 "CCTV": "CCTV", "FIRE_ALARM": "FIRE_ALARM"}
LOGGER = logging.getLogger("database_api")

ALERT_SQL = """
    SELECT al.alert_id AS id, al.rule_id, al.detection_method, al.severity, al.status, al.title, al.summary,
           al.first_ts, al.last_ts, al.detected_ts, al.incident_id, al.asset_id,
           a.name AS asset_name, st.code AS system, l.name AS zone
    FROM alerts al JOIN assets a USING (asset_id) JOIN system_types st USING (system_type_id)
    JOIN locations l USING (location_id)"""


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _dashboard_building_id(conn, building_code):
    if not building_code:
        return None
    row = conn.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,)).fetchone()
    if row is None:
        raise dashboard_core.DashboardError(f"Unknown building_code: {building_code}.")
    return row["building_id"]


@guard
def get_building_id(building_code: str) -> int | None:
    """Resolve a building code for scoped in-process APIs; keep SQL inside A_DB."""
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
            row = cur.fetchone()
        return None if row is None else int(row["building_id"])


@guard
def get_building_codes(building_ids: tuple[int, ...] | frozenset[int]) -> list[str]:
    """Resolve only the caller's authorized building IDs for scoped feature APIs."""
    if not building_ids:
        return []
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT building_code FROM buildings WHERE building_id = ANY(%s) ORDER BY building_code",
                        (list(building_ids),))
            return [row["building_code"] for row in cur.fetchall()]


@guard
def get_dashboard_filter_options() -> tuple[dict, list[dict]]:
    """Return dashboard filter choices and building/system pairs for RBAC filtering."""
    with closing(dashboard_core.open_readonly()) as conn:
        options = dashboard_core.get_filter_options(conn)
        pairs = conn.execute("""SELECT DISTINCT l.building_id, st.code AS system_code
                                  FROM assets a JOIN locations l USING(location_id)
                                  JOIN system_types st USING(system_type_id)""").fetchall()
        return options, pairs


@guard
def get_dashboard_summary(*, system_type: str | None = None, building_id: int | None = None,
                          start_time: str | None = None, end_time: str | None = None) -> dict:
    """Return the validated legacy dashboard summary through the A_DB call point."""
    with closing(dashboard_core.open_readonly()) as conn:
        return dashboard_core.get_dashboard_summary(
            conn, system_type=system_type, building_id=building_id,
            start_time=start_time, end_time=end_time)


@guard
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
        # Scoped callers (allowed_systems set) never see an incident that has any alert outside their systems or building.
        kpi_systems = (allowed_systems if allowed_systems is None or system_code is None
                       else tuple(code for code in allowed_systems if code == system_code))
        scoped = {"building": building_id, "allowed_systems": list(kpi_systems) if kpi_systems is not None else None}
        incidents = conn.execute("""SELECT count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved') AS open_n,
              count(DISTINCT i.incident_id) FILTER (WHERE i.status <> 'resolved' AND i.severity='critical') AS crit_n
              FROM incidents i JOIN locations il USING (location_id)
              WHERE (%(building)s::bigint IS NULL OR il.building_id=%(building)s)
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
                    WHERE x.incident_id=i.incident_id AND xl.building_id<>%(building)s))""",
              scoped).fetchone()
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
                AND (%(allowed_systems)s::text[] IS NULL OR NOT EXISTS (
                    SELECT 1 FROM alerts x JOIN assets xa USING (asset_id)
                    JOIN system_types xs USING (system_type_id)
                    WHERE x.incident_id=i.incident_id AND xs.code<>ALL(%(allowed_systems)s::text[])))
                AND (%(allowed_systems)s::text[] IS NULL OR %(building)s::bigint IS NULL OR NOT EXISTS (
                    SELECT 1 FROM alerts x JOIN assets xa USING (asset_id)
                    JOIN locations xl ON xl.location_id=xa.location_id
                    WHERE x.incident_id=i.incident_id AND xl.building_id<>%(building)s))
              GROUP BY a.asset_id,a.name,st.code HAVING count(DISTINCT i.incident_id)>0 ORDER BY st.code,a.name""",
              {"system": system_code, **scoped}).fetchall()
        bars = [{"asset_id": row["asset_id"], "asset_name": row["asset_name"],
                 "system_type": _SYSTEM_TO_UI[row["system"]], "resolved": int(row["resolved"]),
                 "warning": int(row["warning"]), "critical": int(row["critical"]), "info": int(row["info"])}
                for row in incident_rows]
    return {"window": {"from": _iso(start), "to": _iso(last), "hours": hours, "as_of": _iso(last),
                        "reference": "latest stored record"}, "systems": systems, "kpis": cards,
            "incident_bars": bars}


@guard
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


@guard
def check_ready() -> bool:
    """Return True when PostgreSQL accepts a short, bounded readiness query.

    Connection details, driver selection, and database exceptions stay behind
    the A_DB boundary. HTTP callers decide how to translate the result to HTTP.
    """
    with closing(connection.connect(connect_timeout=3)) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    return True


@guard
def get_latest_alert_cursor() -> int:
    """Return the latest persisted alert ID for alert-stream replay."""
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(alert_id), 0) AS latest_event_id FROM alerts")
            row = cur.fetchone()
    return int(row["latest_event_id"])


@guard
def get_alerts_after(after_id: int, limit: int | None = None) -> list[dict]:
    """Fetch persisted alerts oldest-first after ``after_id``, optionally bounded by ``limit``."""
    query = ALERT_SQL + " WHERE al.alert_id > %s ORDER BY al.alert_id ASC"
    params: tuple[int, ...] = (after_id,)
    if limit is not None:
        query += " LIMIT %s"
        params += (limit,)
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall()


@guard
def get_alert_scope_map(alert_ids: list[int]) -> dict[int, AlertScope]:
    """Return the stored building/system scope for alert IDs used by live delivery."""
    if not alert_ids:
        return {}
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT al.alert_id,l.building_id,st.code AS system_code
                             FROM alerts al JOIN assets a USING(asset_id)
                             JOIN system_types st USING(system_type_id)
                             JOIN locations l USING(location_id)
                            WHERE al.alert_id=ANY(%s)""", (alert_ids,))
            rows = cur.fetchall()
    return {row["alert_id"]: {"building_id": row["building_id"], "system_code": row["system_code"]}
            for row in rows}


@guard
def get_alert_detail(alert_id: int) -> dict | None:
    """Fetch one alert and its stored explanation evidence, or None when absent."""
    with closing(connection.connect()) as conn:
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


@guard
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
    with closing(connection.connect()) as conn:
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


@guard
def get_source_liveness_page(building_code: str | None, source_code: str | None,
                             state: str | None, limit: int, offset: int,
                             validate_building: bool = False) -> SourceLivenessPage | None:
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

    with closing(connection.connect()) as conn:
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


@guard
def get_freshness_page(building_code: str | None, source_code: str | None, asset_code: str | None,
                       metric_code: str | None, state: str | None, limit: int, offset: int,
                       validate_building: bool = False, system_type_code: str | None = None
                       ) -> FreshnessPage | None:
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

    with closing(connection.connect()) as conn:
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


@guard
def get_data_gap_page(building_code: str | None, source_code: str | None, asset_code: str | None,
                      cause: str | None, since: datetime | None, status: str,
                      limit: int, offset: int, validate_building: bool = False,
                      system_type_code: str | None = None
                      ) -> DataGapPage | None:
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

    with closing(connection.connect()) as conn:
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


@guard
def get_equipment_health_data(*, hours: int, system_codes: tuple[str, ...], building_code: str | None,
                              fault_recovery_pairs: tuple[tuple[str, str], ...],
                              not_counted_events: tuple[str, ...], fault_events: tuple[str, ...]
                              ) -> EquipmentHealthData:
    """Read the database inputs for one equipment-health analytics request."""
    with closing(connection.connect()) as conn:
        with conn.cursor() as cur:
            return fetch_equipment_health(
                cur, hours=hours, system_codes=system_codes, building_code=building_code,
                fault_recovery_pairs=fault_recovery_pairs, not_counted_events=not_counted_events,
                fault_events=fault_events,
            )
