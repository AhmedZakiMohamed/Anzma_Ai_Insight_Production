"""Chat's fixed read-only queries (TRANSITIONAL, outside CONTRACT_VERSION). Moved verbatim from ``app/api/chat_lite.py``
in step 16 so the Chat box runs no SQL (O2 keeps these deterministic fallbacks until the owner removes them; step 20 may move
them behind the DB box). Same SQL text, same order, same read-only statement wrapper as before; one ``chat_reads()`` session
uses one cursor of the operational connection, as the chat route did."""
from __future__ import annotations

import re

from app.boxes.db import api as da   # get_alert: the stored alert in the API shape (db_adapter.get_alert, step 20)


def _lookup_asset_name(cur, needle):
    if not needle:
        return None
    rows = _run_readonly_sql(cur, "SELECT asset_id, name FROM assets ORDER BY name")
    needle_l = needle.lower()
    for row in rows:
        if needle_l in row["name"].lower():
            return row["name"]
    return None


def _lookup_location_name(cur, needle):
    if not needle:
        return None
    rows = _run_readonly_sql(cur, "SELECT location_id, name FROM locations ORDER BY name")
    needle_l = needle.lower()
    for row in rows:
        if needle_l in row["name"].lower():
            return row["name"]
    return None


def _metric_latest(cur, metric_name, needle):
    needle = (needle or "").strip()
    if not needle:
        return None, "no_target"
    asset_name = _lookup_asset_name(cur, needle)
    location_name = _lookup_location_name(cur, needle)
    if location_name and (asset_name or "").lower() != needle.lower():
        asset_name = None              # "server room" means the room, not the "Server Room Reader" asset
    where = []
    params = [metric_name]
    if asset_name:
        where.append("a.name = %s")
        params.append(asset_name)
    elif location_name:
        where.append("l.name = %s")
        params.append(location_name)
    else:
        where.append("(a.name ILIKE %s OR l.name ILIKE %s)")
        params.extend([f"%{needle}%", f"%{needle}%"])
    sql = f"""
        SELECT a.name AS asset_name, l.name AS location_name, mt.name AS metric_name, t.ts, t.value
        FROM telemetry_records t
        JOIN metric_types mt ON mt.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        WHERE mt.name = %s AND ({' OR '.join(where)})
        ORDER BY t.ts DESC
        LIMIT 1
    """
    rows = _run_readonly_sql(cur, sql, tuple(params))
    if not rows:
        return None, "no_data"
    row = rows[0]
    return row, "ok"


def _camera_as_of(cur):
    latest = _run_readonly_sql(cur, """SELECT max(er.ts) AS ts FROM event_records er
                                       JOIN event_types et ON et.event_type_id = er.event_type_id
                                       WHERE et.name IN ('camera_offline', 'camera_online')""")
    return latest[0]["ts"] if latest else None


def _offline_cameras(cur):
    sql = """
        WITH latest AS (
            SELECT er.asset_id,
                   er.ts,
                   et.name AS event_type,
                   ROW_NUMBER() OVER (PARTITION BY er.asset_id, et.name ORDER BY er.ts DESC) AS rn
            FROM event_records er
            JOIN event_types et ON et.event_type_id = er.event_type_id
            WHERE et.name IN ('camera_offline', 'camera_online')
        )
        SELECT a.asset_id, a.name AS asset_name,
               MAX(CASE WHEN l.event_type = 'camera_offline' THEN l.ts END) AS last_offline,
               MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END) AS last_online
        FROM latest l
        JOIN assets a ON a.asset_id = l.asset_id
        WHERE l.rn = 1
        GROUP BY a.asset_id, a.name
        HAVING MAX(CASE WHEN l.event_type = 'camera_offline' THEN l.ts END) > MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END)
            OR MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END) IS NULL
        ORDER BY a.name
    """
    return _run_readonly_sql(cur, sql)


def _open_incidents(cur):
    sql = """
        SELECT i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts,
               COALESCE(array_agg(a.alert_id ORDER BY a.first_ts), ARRAY[]::bigint[]) AS alert_ids
        FROM incidents i
        LEFT JOIN alerts a ON a.incident_id = i.incident_id
        WHERE i.status <> 'resolved'
        GROUP BY i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts
        ORDER BY CASE i.severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
                 i.first_ts DESC
        LIMIT 6
    """
    return _run_readonly_sql(cur, sql)


def _open_incident_count(cur):
    return int(_run_readonly_sql(cur, "SELECT COUNT(*) AS n FROM incidents WHERE status <> %s", ("resolved",))[0]["n"])


def _crac_latest_temperature(cur):
    sql = """
        SELECT a.asset_id, a.name AS asset_name, l.name AS zone, st.code AS system,
               m.name AS metric_name, t.ts, t.value
        FROM telemetry_records t
        JOIN metric_types m ON m.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        JOIN system_types st ON st.system_type_id = a.system_type_id
        WHERE st.code = 'HVAC' AND a.name ILIKE %s AND m.name = 'temperature'
        ORDER BY t.ts DESC, t.telemetry_id DESC
        LIMIT 1
    """
    return _run_readonly_sql(cur, sql, ("%crac%",))


def _latest_high_temp_alert(cur, asset_id):
    alert_sql = """
        SELECT alert_id, severity, title, first_ts, last_ts, asset_id
        FROM alerts
        WHERE asset_id = %s AND rule_id = 'HVAC_HIGH_TEMP'
        ORDER BY detected_ts DESC
        LIMIT 1
    """
    return _run_readonly_sql(cur, alert_sql, (asset_id,))


def _safe_sql(sql_text: str) -> str:
    text = (sql_text or "").strip()
    if not text:
        raise ValueError("empty SQL")
    if ";" in text:
        raise ValueError("multiple statements are not allowed")
    if not re.match(r"^(with|select)\b", text, re.I):
        raise ValueError("only SELECT/WITH queries are allowed")
    upper = text.upper()
    blocked = [
        "DELETE ", "UPDATE ", "INSERT ", "DROP ", "ALTER ", "CREATE ", "TRUNCATE ",
        "GRANT ", "REVOKE ", "COMMIT ", "ROLLBACK ", "BEGIN ", "CALL ", "EXEC ", "MERGE ", "COPY ",
        " CREATE", " DROP", " UPDATE", " DELETE", " INSERT",
    ]
    if any(token in upper for token in blocked):
        raise ValueError("destructive SQL is not allowed")
    # enum values in the schema are lowercase; the model sometimes writes 'CRITICAL' / 'RESOLVED'
    text = re.sub(r"'(CRITICAL|WARNING|INFO|OPEN|ACKNOWLEDGED|RESOLVED)'",
                  lambda m: "'" + m.group(1).lower() + "'", text)
    if " LIMIT " not in upper:
        text = f"{text.rstrip(';')} LIMIT 200"
    return text


def _run_readonly_sql(cur, sql_text: str, params=None):
    sql_text = _safe_sql(sql_text)
    try:
        cur.execute("BEGIN")
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute(sql_text, params or ())
        return cur.fetchall()
    except Exception:
        cur.connection.rollback()
        raise


def _count_alerts(cur, *, severity=None, open_only=False, hours=None):
    sql = "SELECT COUNT(*) AS n FROM alerts WHERE 1 = 1"
    params = []
    if hours is not None:
        sql += " AND detected_ts >= NOW() - %s * interval '1 hour'"
        params.append(hours)
    if open_only:
        sql += " AND status <> %s"
        params.append("resolved")
    if severity is not None:
        sql += " AND severity = %s"
        params.append(severity)
    rows = _run_readonly_sql(cur, sql, tuple(params))
    return int(rows[0]["n"]) if rows else 0


class ChatReadsImpl:
    """One ``ChatReads`` session over one dict-row cursor. The module functions are looked up at call time, so a test can
    patch ``_run_readonly_sql``."""

    def __init__(self, cur):
        self.cur = cur

    def metric_latest(self, metric_name, needle):
        return _metric_latest(self.cur, metric_name, needle)

    def camera_status_as_of(self):
        return _camera_as_of(self.cur)

    def offline_cameras(self):
        return _offline_cameras(self.cur)

    def count_alerts(self, *, severity=None, open_only=False, hours=None):
        return _count_alerts(self.cur, severity=severity, open_only=open_only, hours=hours)

    def open_incidents(self):
        return _open_incidents(self.cur)

    def open_incident_count(self):
        return _open_incident_count(self.cur)

    def crac_latest_temperature(self):
        return _crac_latest_temperature(self.cur)

    def latest_high_temp_alert(self, asset_id):
        return _latest_high_temp_alert(self.cur, asset_id)

    def get_alert(self, alert_id):
        return da.get_alert(self.cur, alert_id)
