"""SQL of the connector manifest registry (migration 026) and of the read-only connector status / mapping review (G2).

Cursor functions: they run on the caller's cursor, never commit and return plain data (the DB box imports no other box). The
manifest rows hold no secret. The review reads the inventory snapshot tables (migration 025) and ``asset_external_ids``: it never
writes, and it returns no inventory ``metadata``.
"""
from __future__ import annotations

from typing import Any, Collection

from app.boxes.db.impl.provider import json_param

_MANIFEST_COLUMNS = "adapter_id, version, api_contract, vendor, capabilities, manifest, registered_at"
MAX_STATUS_SOURCES = 200   # one page of sources; the status list is not paginated


def manifests_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.connector_manifests') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def register_manifest_row(cur, doc: dict[str, Any], registered_by_source_id: int | None) -> str:
    """Insert the validated manifest. 'created'; 'replay' when the same (id, version) holds the same document; 'conflict'
    when it holds a different one (a registered manifest is never overwritten)."""
    cur.execute(
        """INSERT INTO connector_manifests (adapter_id, version, api_contract, vendor, capabilities, manifest, registered_by_source_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (adapter_id, version) DO NOTHING RETURNING adapter_id""",
        (doc["id"], doc["version"], doc["api_contract"], doc["vendor"], json_param(cur, list(doc["capabilities"])),
         json_param(cur, doc), registered_by_source_id))
    if cur.fetchone() is not None:
        return "created"
    cur.execute("SELECT manifest FROM connector_manifests WHERE adapter_id=%s AND version=%s", (doc["id"], doc["version"]))
    return "replay" if cur.fetchone()["manifest"] == doc else "conflict"


def list_manifest_rows(cur) -> list[dict[str, Any]]:
    cur.execute(f"SELECT {_MANIFEST_COLUMNS} FROM connector_manifests ORDER BY adapter_id, version")
    return [dict(r) for r in cur.fetchall()]


def get_manifest_row(cur, adapter_id: str, version: str | None) -> dict[str, Any] | None:
    """The given version, or the most recently registered one when ``version`` is None."""
    if version is None:
        cur.execute(f"SELECT {_MANIFEST_COLUMNS} FROM connector_manifests WHERE adapter_id=%s "
                    "ORDER BY registered_at DESC, version DESC LIMIT 1", (adapter_id,))
    else:
        cur.execute(f"SELECT {_MANIFEST_COLUMNS} FROM connector_manifests WHERE adapter_id=%s AND version=%s",
                    (adapter_id, version))
    row = cur.fetchone()
    return dict(row) if row else None


def source_status_rows(cur, building_ids: Collection[int] | None, source_code: str | None) -> list[dict[str, Any]]:
    """Sources inside ``building_ids`` (None = every building; an empty collection = none). Liveness is the stored snapshot
    (``source_liveness_current``), never recomputed here. ``last_error`` is returned raw: the box reduces it to a category."""
    where, params = [], []
    if building_ids is not None:
        where.append("s.building_id = ANY(%s)")
        params.append(sorted(building_ids))
    if source_code is not None:
        where.append("s.source_code = %s")
        params.append(source_code)
    cur.execute(f"""SELECT s.source_id, s.source_code, b.building_code, s.status, s.connector_name, s.connector_version,
                           s.last_received_at, s.last_success_at, s.last_error_at, s.last_error,
                           l.state AS liveness_state, l.reason_code AS liveness_reason_code,
                           l.evaluated_at AS liveness_evaluated_at, l.age_seconds AS liveness_age_seconds,
                           (SELECT m.capabilities FROM connector_manifests m WHERE m.adapter_id = s.connector_name
                             ORDER BY m.registered_at DESC, m.version DESC LIMIT 1) AS capabilities
                    FROM data_sources s JOIN buildings b ON b.building_id = s.building_id
                    LEFT JOIN source_liveness_current l ON l.source_id = s.source_id
                    {('WHERE ' + ' AND '.join(where)) if where else ''}
                    ORDER BY s.source_code LIMIT {MAX_STATUS_SOURCES}""", params)
    return [dict(r) for r in cur.fetchall()]


def latest_snapshot(cur, source_id: int, evidence_origin: str) -> dict[str, Any] | None:
    cur.execute("""SELECT snapshot_pk, snapshot_id, generated_at, evidence_origin, scope, complete, local_coverage, site_coverage,
                          authority, asset_count, point_count
                   FROM inventory_snapshots WHERE source_id=%s AND evidence_origin=%s
                   ORDER BY generated_at DESC, snapshot_pk DESC LIMIT 1""", (source_id, evidence_origin))
    row = cur.fetchone()
    return dict(row) if row else None


def mapping_counts(cur, source_id: int, snapshot_pk: int) -> dict[str, int]:
    """Assets and points of one snapshot, split by whether the source's asset id is mapped to a Core asset. A point counts as
    mapped when its device (asset_external_id) is mapped: Core stores no point -> metric mapping."""
    cur.execute("""SELECT count(*) AS assets, count(m.asset_id) AS assets_mapped
                   FROM inventory_snapshot_assets a
                   LEFT JOIN asset_external_ids m ON m.source_id=%s AND m.external_id=a.external_id
                   WHERE a.snapshot_pk=%s""", (source_id, snapshot_pk))
    assets = cur.fetchone()
    cur.execute("""SELECT count(*) AS points, count(m.asset_id) AS points_mapped
                   FROM inventory_snapshot_points p
                   LEFT JOIN asset_external_ids m ON m.source_id=%s AND m.external_id=p.asset_external_id
                   WHERE p.snapshot_pk=%s""", (source_id, snapshot_pk))
    points = cur.fetchone()
    return {"assets": assets["assets"], "assets_mapped": assets["assets_mapped"],
            "points": points["points"], "points_mapped": points["points_mapped"]}


def mapping_review_points(cur, source_id: int, snapshot_pk: int, mapped: bool | None, limit: int, offset: int
                          ) -> tuple[int, list[dict[str, Any]]]:
    """(total matching, one page) of the snapshot's points with the Core device they resolve to (None = unmapped).
    ``mapped``: True / False filter, None = all. Names and units are the source's own; inventory metadata is not read."""
    clause = "" if mapped is None else ("AND m.asset_id IS NOT NULL" if mapped else "AND m.asset_id IS NULL")
    join = """FROM inventory_snapshot_points p
              LEFT JOIN asset_external_ids m ON m.source_id=%s AND m.external_id=p.asset_external_id
              LEFT JOIN assets a ON a.asset_id=m.asset_id
              LEFT JOIN system_types st ON st.system_type_id=a.system_type_id
              WHERE p.snapshot_pk=%s """ + clause
    cur.execute(f"SELECT count(*) AS n {join}", (source_id, snapshot_pk))
    total = cur.fetchone()["n"]
    cur.execute(f"""SELECT p.external_id AS point_id, p.name, p.data_type, p.unit, p.asset_external_id,
                           a.asset_code, a.name AS asset_name, st.code AS system_code
                    {join} ORDER BY p.external_id LIMIT %s OFFSET %s""", (source_id, snapshot_pk, limit, offset))
    return total, [dict(r) for r in cur.fetchall()]
