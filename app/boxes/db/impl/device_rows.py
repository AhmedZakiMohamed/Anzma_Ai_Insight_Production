"""SQL of the Device problems screen (migration 051). Cursor functions: the caller's cursor, no commit, plain data."""
from __future__ import annotations

# The explicit connect / disconnect events (DESIGN.md). offline_start / offline_end carry no event_class in the catalogue,
# so the class is given here by name.
_DOWN = ("offline_start", "camera_offline", "link_down")
_UP = ("offline_end", "camera_online", "link_up")


def device_asset_rows(cur, asset_id: int | None = None) -> list[dict]:
    cur.execute("""SELECT a.asset_id, a.asset_code, a.name AS asset_name, l.building_id, b.building_code, st.code AS system_code
                     FROM assets a
                     JOIN locations l ON l.location_id = a.location_id
                     JOIN buildings b ON b.building_id = l.building_id
                     JOIN system_types st ON st.system_type_id = a.system_type_id
                    WHERE %(a)s::bigint IS NULL OR a.asset_id = %(a)s
                    ORDER BY a.asset_id""", {"a": asset_id})
    return cur.fetchall()


def device_event_rows(cur, asset_ids: list[int]) -> list[dict]:
    # shortcut: every connect/disconnect event ever, on each read; store outages once there are very many events
    cur.execute("""SELECT er.event_id, er.ts, et.name AS event_type,
                          CASE WHEN et.name = ANY(%(down)s) THEN 'FAULT_OPEN' ELSE 'FAULT_CLOSE' END AS event_class,
                          er.source_id, ds.source_code, er.source_event_id, a.asset_id, a.asset_code, a.name AS asset_name
                     FROM event_records er
                     JOIN event_types et ON et.event_type_id = er.event_type_id
                     JOIN assets a ON a.asset_id = er.asset_id
                     LEFT JOIN data_sources ds ON ds.source_id = er.source_id
                    WHERE er.asset_id = ANY(%(ids)s) AND et.name = ANY(%(all)s)
                    ORDER BY er.ts, er.event_id""",
                {"ids": asset_ids, "down": list(_DOWN), "all": list(_DOWN + _UP)})
    return cur.fetchall()


def device_last_data_rows(cur, asset_ids: list[int]) -> list[dict]:
    """The newest stored record of each asset (None: it never sent any)."""
    cur.execute("""SELECT i.asset_id, GREATEST(
                          (SELECT max(ts) FROM event_records e WHERE e.asset_id = i.asset_id),
                          (SELECT max(ts) FROM telemetry_records t WHERE t.asset_id = i.asset_id),
                          (SELECT max(observed_at) FROM equipment_state_records s WHERE s.asset_id = i.asset_id)) AS last_data_at
                     FROM unnest(%s::bigint[]) AS i(asset_id)""", (asset_ids,))
    return cur.fetchall()


def device_review_rows(cur, asset_ids: list[int]) -> list[dict]:
    cur.execute("""SELECT r.asset_id, r.action, r.reason, r.ticket_id, r.created_at, u.display_name AS user_name,
                          t.status AS ticket_status, t.validated_at AS ticket_validated_at
                     FROM device_reviews r
                     LEFT JOIN users u ON u.user_id = r.user_id
                     LEFT JOIN tickets t ON t.ticket_id = r.ticket_id
                    WHERE r.asset_id = ANY(%s)
                    ORDER BY r.review_id""", (asset_ids,))
    return cur.fetchall()


def insert_device_review(cur, asset_id: int, action: str, reason: str, ticket_id: int | None, user_id: int) -> None:
    cur.execute("INSERT INTO device_reviews(asset_id, action, reason, ticket_id, user_id) VALUES (%s,%s,%s,%s,%s)",
                (asset_id, action, reason, ticket_id, user_id))


def lock_device(cur, asset_id: int) -> None:
    """One review or ticket at a time for a device, until commit."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('anzma_device'), %s::int)", (asset_id,))


def device_incident_ticket_ids(cur, asset_id: int) -> list[int]:
    """Tickets of incidents that have an alert naming the asset."""
    cur.execute("""SELECT t.ticket_id FROM tickets t
                    WHERE t.incident_id IN (SELECT incident_id FROM alerts WHERE asset_id=%s)""", (asset_id,))
    return [row["ticket_id"] for row in cur.fetchall()]
