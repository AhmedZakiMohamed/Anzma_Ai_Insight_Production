"""Shared PostgreSQL queries for persisted alerts."""

ALERT_SQL = """
    SELECT al.alert_id AS id, al.rule_id, al.detection_method, al.severity, al.status, al.title, al.summary,
           al.first_ts, al.last_ts, al.detected_ts, al.incident_id, al.asset_id,
           a.name AS asset_name, st.code AS system, l.name AS zone
    FROM alerts al JOIN assets a USING (asset_id) JOIN system_types st USING (system_type_id)
    JOIN locations l USING (location_id)"""
