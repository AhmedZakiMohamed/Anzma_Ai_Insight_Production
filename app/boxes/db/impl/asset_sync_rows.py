"""SQL of ``sync_assets`` (Ingestion box; migration 034): the assets, locations and links created from a source's inventory.

Cursor functions: they run on the caller's cursor, never commit and return plain data. ``asset_external_ids`` rows can never be
updated or deleted (migration 015), so the caller decides everything before it inserts one.
"""
from __future__ import annotations

from typing import Any

from app.boxes.db.impl.provider import json_param


def asset_sync_schema_ready(cur) -> bool:
    cur.execute("""SELECT to_regclass('public.discovery_runs') IS NOT NULL AND to_regclass('public.connector_setup_audit') IS NOT NULL
                          AND EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
                                      AND table_name = 'asset_external_ids' AND column_name = 'origin') AS ok""")
    return bool(cur.fetchone()["ok"])


def asset_sync_source(cur, source_code: str) -> dict[str, Any] | None:
    cur.execute("SELECT source_id, building_id, status FROM data_sources WHERE source_code = %s", (source_code,))
    row = cur.fetchone()
    return dict(row) if row else None


def lock_asset_sync(cur, test_data: bool) -> None:
    """Until the transaction ends: one sync at a time and no other link is inserted (hand mapping waits; reads do not). For test data
    also no discovery run is inserted, so "no live run exists" stays true up to the commit."""
    cur.execute("SET LOCAL lock_timeout = '5s'")   # a busy table is a retryable error, not a hung request
    cur.execute("LOCK TABLE asset_external_ids IN SHARE ROW EXCLUSIVE MODE")
    if test_data:
        cur.execute("LOCK TABLE discovery_runs IN SHARE MODE")


def live_discovery_run_exists(cur) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM discovery_runs WHERE NOT test_data) AS found")
    return bool(cur.fetchone()["found"])


def has_links(cur, origin: str) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM asset_external_ids WHERE origin = %s) AS found", (origin,))
    return bool(cur.fetchone()["found"])


def source_has_run(cur, source_id: int, test_data: bool) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM discovery_runs WHERE source_id = %s AND test_data = %s) AS found", (source_id, test_data))
    return bool(cur.fetchone()["found"])


def asset_code_in_building(cur, building_id: int, asset_code: str) -> bool:
    cur.execute("""SELECT EXISTS (SELECT 1 FROM assets a JOIN locations l USING (location_id)
                                  WHERE l.building_id = %s AND a.asset_code = %s) AS found""", (building_id, asset_code))
    return bool(cur.fetchone()["found"])


def asset_sync_mapping(cur, source_id: int, external_id: str) -> dict[str, Any] | None:
    cur.execute("""SELECT x.asset_id, x.origin, a.name, a.location_id, st.code AS category
                   FROM asset_external_ids x JOIN assets a USING (asset_id) JOIN system_types st USING (system_type_id)
                   WHERE x.source_id = %s AND x.external_id = %s""", (source_id, external_id))
    row = cur.fetchone()
    return dict(row) if row else None


def asset_sync_locations(cur, building_id: int, name: str) -> list[dict[str, Any]]:
    """Locations of the building with this name ignoring case, the exact spelling first (so a repeat picks the same row)."""
    cur.execute("""SELECT location_id, floor FROM locations WHERE building_id = %s AND lower(name) = lower(%s)
                   ORDER BY (name = %s) DESC, location_id""", (building_id, name, name))
    return [dict(r) for r in cur.fetchall()]


def insert_location(cur, building_id: int, floor: int, name: str) -> int:
    cur.execute("INSERT INTO locations (building_id, floor, name) VALUES (%s,%s,%s) RETURNING location_id", (building_id, floor, name))
    return cur.fetchone()["location_id"]


def insert_discovered_asset(cur, asset_code: str, name: str, asset_type: str, category: str, location_id: int) -> int:
    cur.execute("""INSERT INTO assets (asset_code, name, asset_type, system_type_id, location_id)
                   VALUES (%s,%s,%s,(SELECT system_type_id FROM system_types WHERE code = %s),%s) RETURNING asset_id""",
                (asset_code, name, asset_type, category, location_id))
    return cur.fetchone()["asset_id"]


def insert_discovered_mapping(cur, source_id: int, external_id: str, asset_id: int, origin: str) -> None:
    cur.execute("INSERT INTO asset_external_ids (source_id, external_id, asset_id, origin) VALUES (%s,%s,%s,%s)",
                (source_id, external_id, asset_id, origin))


def update_discovered_asset(cur, asset_id: int, name: str, location_id: int) -> None:
    cur.execute("UPDATE assets SET name = %s, location_id = %s WHERE asset_id = %s", (name, location_id, asset_id))


def insert_connector_setup_audit(cur, source_id: int, action_code: str, details: dict[str, Any]) -> None:
    """``actor_user_id`` stays NULL: it references the retired UUID users table; a user id goes in ``details``."""
    cur.execute("INSERT INTO connector_setup_audit (source_id, action_code, details) VALUES (%s,%s,%s)",
                (source_id, action_code, json_param(cur, details)))
