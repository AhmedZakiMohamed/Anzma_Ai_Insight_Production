"""PostgreSQL read implementation for the equipment-health analytics operation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any


@dataclass(frozen=True)
class EquipmentHealthData:
    first_ts: datetime | None
    last_ts: datetime | None
    start: datetime | None
    end: datetime | None
    building_found: bool
    rows: list[dict[str, Any]]


def fetch(cursor, *, hours: int, system_codes: tuple[str, ...], building_code: str | None,
          fault_recovery_pairs: tuple[tuple[str, str], ...], not_counted_events: tuple[str, ...],
          fault_events: tuple[str, ...]) -> EquipmentHealthData:
    cursor.execute(
        """SELECT MIN(ts) AS first_ts, MAX(ts) AS last_ts
             FROM (SELECT ts FROM v_telemetry_valid UNION ALL SELECT ts FROM event_records) AS all_ts"""
    )
    extent = cursor.fetchone()
    first, last = extent["first_ts"], extent["last_ts"]
    if first is None:
        return EquipmentHealthData(None, None, None, None, True, [])

    building_id = None
    if building_code:
        cursor.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
        building = cursor.fetchone()
        if building is None:
            return EquipmentHealthData(first, last, None, None, False, [])
        building_id = building["building_id"]

    start, end = last - timedelta(hours=hours), last + timedelta(seconds=1)
    pair_values = ", ".join("('%s', '%s')" % pair for pair in fault_recovery_pairs)
    paired_event_types = [event_type for pair in fault_recovery_pairs for event_type in pair]
    cursor.execute(f"""
        WITH scope AS (
            SELECT a.asset_id, a.name, st.code AS system, b.name AS building, l.floor, l.name AS zone
            FROM assets a JOIN system_types st USING (system_type_id)
            JOIN locations l USING (location_id) JOIN buildings b USING (building_id)
            WHERE st.code = ANY(%(systems)s::text[])
              AND (%(building)s::bigint IS NULL OR l.building_id=%(building)s::bigint)),
        fault_pairs(fault_type, recovery_type) AS (VALUES {pair_values}),
        latest_fault_state AS (
            SELECT DISTINCT ON (x.asset_id, fp.fault_type)
                   x.asset_id, fp.fault_type, et.name AS event_type, x.severity, x.ts
            FROM event_records x JOIN event_types et USING (event_type_id)
            JOIN fault_pairs fp ON et.name IN (fp.fault_type, fp.recovery_type)
            WHERE x.ts < %(end)s
            ORDER BY x.asset_id, fp.fault_type, x.ts DESC, x.event_id DESC),
        active_pair_fault_stats AS (
            SELECT lfs.asset_id,
                   count(*) FILTER (WHERE lfs.severity = 'critical' AND NOT EXISTS (
                       SELECT 1 FROM alerts al
                       WHERE al.asset_id = lfs.asset_id AND al.severity = lfs.severity
                         AND al.status = 'resolved' AND lfs.ts BETWEEN al.first_ts AND al.last_ts
                   )) AS critical_n,
                   count(*) FILTER (WHERE lfs.severity = 'warning' AND NOT EXISTS (
                       SELECT 1 FROM alerts al
                       WHERE al.asset_id = lfs.asset_id AND al.severity = lfs.severity
                         AND al.status = 'resolved' AND lfs.ts BETWEEN al.first_ts AND al.last_ts
                   )) AS warning_n
            FROM latest_fault_state AS lfs
            WHERE lfs.event_type = lfs.fault_type
            GROUP BY lfs.asset_id),
        active_alert_stats AS (
            SELECT asset_id,
                   count(*) FILTER (WHERE severity = 'critical') AS critical_alerts,
                   count(*) FILTER (WHERE severity = 'warning') AS warning_alerts
            FROM alerts
            WHERE status IN ('open', 'acknowledged')
            GROUP BY asset_id),
        ev AS (
            SELECT x.asset_id,
                   count(*) FILTER (WHERE et.name <> ALL(%(skip)s)) AS events,
                   count(*) FILTER (WHERE et.name = ANY(%(faults)s)) AS faults,
                   count(*) FILTER (WHERE x.severity = 'warning'
                       AND et.name <> ALL(%(paired_types)s)
                       AND NOT EXISTS (
                           SELECT 1 FROM alerts al
                           WHERE al.asset_id = x.asset_id AND al.severity = 'warning'
                             AND al.status = 'resolved' AND x.ts BETWEEN al.first_ts AND al.last_ts
                       )) AS warnings,
                   count(*) FILTER (WHERE x.severity = 'critical') AS criticals,
                   count(*) FILTER (WHERE x.severity = 'critical'
                       AND et.name <> ALL(%(paired_types)s)
                       AND NOT EXISTS (
                           SELECT 1 FROM alerts al
                           WHERE al.asset_id = x.asset_id AND al.severity = 'critical'
                             AND al.status = 'resolved' AND x.ts BETWEEN al.first_ts AND al.last_ts
                       )) AS point_criticals,
                   count(*) FILTER (WHERE et.name = 'heartbeat') AS heartbeats
            FROM event_records x JOIN event_types et USING (event_type_id)
            WHERE x.ts >= %(start)s AND x.ts < %(end)s GROUP BY x.asset_id),
        tel AS (SELECT asset_id, count(*) AS n FROM v_telemetry_valid
                WHERE ts >= %(start)s AND ts < %(end)s GROUP BY asset_id),
        ever AS (SELECT asset_id FROM v_telemetry_valid GROUP BY asset_id
                 UNION SELECT asset_id FROM event_records GROUP BY asset_id),
        seen AS (SELECT asset_id, max(ts) AS last_seen FROM (
                     SELECT asset_id, ts FROM v_telemetry_valid WHERE ts < %(end)s
                     UNION ALL SELECT asset_id, ts FROM event_records WHERE ts < %(end)s) u
                 GROUP BY asset_id)
        SELECT s.*, COALESCE(e.events,0) AS events, COALESCE(e.faults,0) AS faults,
               COALESCE(e.warnings,0) AS warnings, COALESCE(e.criticals,0) AS criticals,
               COALESCE(e.point_criticals,0) + COALESCE(ap.critical_n,0)
                   + COALESCE(aa.critical_alerts,0) AS active_criticals,
               COALESCE(ap.warning_n,0) + COALESCE(aa.warning_alerts,0) AS active_warning_alerts,
               COALESCE(e.heartbeats,0) AS heartbeats, COALESCE(t.n,0) AS telemetry,
               (s.asset_id IN (SELECT asset_id FROM ever)) AS reports, seen.last_seen
        FROM scope s LEFT JOIN ev e USING (asset_id) LEFT JOIN tel t USING (asset_id)
        LEFT JOIN active_pair_fault_stats ap USING (asset_id) LEFT JOIN seen USING (asset_id)
        LEFT JOIN active_alert_stats aa USING (asset_id)
        ORDER BY s.system, s.name""", {
            "systems": list(system_codes), "building": building_id, "start": start, "end": end,
            "skip": list(not_counted_events), "paired_types": paired_event_types,
            "faults": list(fault_events),
        })
    rows = cursor.fetchall()
    return EquipmentHealthData(first, last, start, end, True, rows)
