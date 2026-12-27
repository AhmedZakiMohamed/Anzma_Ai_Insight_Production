"""SQL of the inventory snapshot store (migrations 025 and 028: inventory/1.2 adds ``holds_points``, NULL for 1.1; 031: the 1.3 labels, NULL before 1.3). Cursor functions: they run on the caller's cursor, never commit and
return plain data. They take and return plain dicts (the DB box imports no other box).

These functions only INSERT into the ``inventory_*`` tables (the tables refuse UPDATE and DELETE) and upsert the
authority pointer. Nothing here reads or writes ``assets``, ``asset_external_ids`` or ``connector_discovered_assets``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.boxes.db.impl.provider import json_param

_LOCK_NAMESPACE = 1_025_001  # advisory-lock namespace for "inventory of one source"
_SNAPSHOT_COLUMNS = """snapshot_pk, snapshot_id, contract_version, connector_id, connector_version, generated_at,
       received_at, evidence_origin, scope, complete, local_coverage, site_coverage, content_hash, evidence_digest,
       asset_count, point_count, authority, authority_reason"""


def inventory_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.inventory_snapshots') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def lock_inventory_source(cur, source_id: int) -> None:
    """Serialise receipt + promotion for one source until the transaction ends."""
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (_LOCK_NAMESPACE, int(source_id) % 2_147_483_647))


def find_inventory_snapshot(cur, source_id: int, snapshot_id: str) -> dict[str, Any] | None:
    cur.execute(f"SELECT {_SNAPSHOT_COLUMNS} FROM inventory_snapshots WHERE source_id = %s AND snapshot_id = %s",
                (source_id, snapshot_id))
    row = cur.fetchone()
    return dict(row) if row else None


def authoritative_generated_at(cur, source_id: int, evidence_origin: str, scope: str) -> datetime | None:
    cur.execute("""SELECT s.generated_at FROM inventory_authority a JOIN inventory_snapshots s USING (snapshot_pk)
                   WHERE a.source_id = %s AND a.evidence_origin = %s AND a.scope = %s""",
                (source_id, evidence_origin, scope))
    row = cur.fetchone()
    return row["generated_at"] if row else None


def insert_inventory_snapshot(cur, source_id: int, snap: dict[str, Any], *, authority: str, authority_reason: str) -> int:
    """``snap`` keys: snapshot_id, contract_version (inventory/1.1, 1.2 or 1.3; 1.1 when absent), connector_id, connector_version, generated_at, evidence_origin, scope, complete,
    local_coverage, site_coverage, content_hash, evidence_digest, issues [(kind, code, count)], assets, points."""
    cur.execute(
        """INSERT INTO inventory_snapshots
           (source_id, snapshot_id, contract_version, connector_id, connector_version, generated_at, evidence_origin,
            scope, complete, local_coverage, site_coverage, content_hash, evidence_digest, asset_count, point_count,
            authority, authority_reason)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING snapshot_pk""",
        (source_id, snap["snapshot_id"], snap.get("contract_version", "inventory/1.1"), snap["connector_id"], snap["connector_version"], snap["generated_at"],
         snap["evidence_origin"], snap["scope"], snap["complete"], snap["local_coverage"], snap["site_coverage"],
         snap["content_hash"], snap["evidence_digest"], len(snap["assets"]), len(snap["points"]), authority,
         authority_reason))
    pk = cur.fetchone()["snapshot_pk"]
    if snap["issues"]:
        cur.executemany("INSERT INTO inventory_snapshot_issues (snapshot_pk, kind, code, issue_count) VALUES (%s,%s,%s,%s)",
                        [(pk, k, c, n) for k, c, n in snap["issues"]])
    if snap["assets"]:
        cur.executemany(
            """INSERT INTO inventory_snapshot_assets
               (snapshot_pk, external_id, asset_type, name, parent_external_id, location, metadata, holds_points,
                role, system, category, safety, number, vendor)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(pk, a["external_id"], a["asset_type"], a["name"], a["parent_external_id"], a["location"],
              json_param(cur, a["metadata"]) if a["metadata"] is not None else None, a.get("holds_points"),
              a.get("role"), a.get("system"), a.get("category"), a.get("safety"), a.get("number"), a.get("vendor")) for a in snap["assets"]])
    if snap["points"]:
        cur.executemany(
            """INSERT INTO inventory_snapshot_points
               (snapshot_pk, external_id, asset_external_id, data_type, name, unit, metadata)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            [(pk, p["external_id"], p["asset_external_id"], p["data_type"], p["name"], p["unit"],
              json_param(cur, p["metadata"]) if p["metadata"] is not None else None) for p in snap["points"]])
    return pk


def set_inventory_authority(cur, source_id: int, evidence_origin: str, scope: str, snapshot_pk: int) -> None:
    cur.execute(
        """INSERT INTO inventory_authority (source_id, evidence_origin, scope, snapshot_pk) VALUES (%s,%s,%s,%s)
           ON CONFLICT (source_id, evidence_origin, scope)
           DO UPDATE SET snapshot_pk = EXCLUDED.snapshot_pk, promoted_at = now()""",
        (source_id, evidence_origin, scope, snapshot_pk))


def _issues_for(cur, snapshot_pk: int) -> list[dict[str, Any]]:
    cur.execute("""SELECT kind, code, issue_count AS count FROM inventory_snapshot_issues
                   WHERE snapshot_pk = %s ORDER BY kind, code""", (snapshot_pk,))
    return [dict(r) for r in cur.fetchall()]


def inventory_state(cur, source_id: int) -> dict[str, Any]:
    """Per evidence origin: the newest snapshot received (whatever its state) and the authoritative local-server snapshot
    (None when none was ever promoted). Counts and coverage only: no asset or evidence content."""
    state: dict[str, Any] = {}
    for origin in ("lab_restored_backup", "live_customer_site"):
        cur.execute(f"""SELECT {_SNAPSHOT_COLUMNS} FROM inventory_snapshots
                        WHERE source_id = %s AND evidence_origin = %s
                        ORDER BY generated_at DESC, snapshot_pk DESC LIMIT 1""", (source_id, origin))
        latest = cur.fetchone()
        cur.execute(f"""SELECT {', '.join('s.' + c.strip() for c in _SNAPSHOT_COLUMNS.split(','))}
                        FROM inventory_authority a JOIN inventory_snapshots s USING (snapshot_pk)
                        WHERE a.source_id = %s AND a.evidence_origin = %s AND a.scope = 'local_server'""",
                    (source_id, origin))
        authoritative = cur.fetchone()
        state[origin] = {
            "latest": None if not latest else {**dict(latest), "issues": _issues_for(cur, latest["snapshot_pk"])},
            "authoritative_local_server": None if not authoritative else dict(authoritative),
        }
    return state
