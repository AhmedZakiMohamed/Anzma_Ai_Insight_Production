"""SQL of the Discovery box (migrations 027 and 033), plus one read of the stored inventory snapshot (migration 025) that feeds it.

Cursor functions: they run on the caller's cursor, never commit and return plain data (the DB box imports no other box). Rows are
only INSERTed: a run, its raw nodes, its tree and its audit line are never updated or deleted (only ``discovery_item_settings`` is updated in place). Nothing here touches ``assets`` or
``asset_external_ids`` except a read of ``asset_external_ids`` to tell which inventory devices have no Core mapping.
"""
from __future__ import annotations

from typing import Any

from app.boxes.db.impl.provider import json_param

_LOCK_NAMESPACE = 1_027_001      # advisory-lock namespace for "discovery of one source"
MAX_INVENTORY_NODES = 50_001     # one more than the Discovery run limit, so the box can refuse an oversized listing
_RUN_COLUMNS = "run_id, created_at, complete, node_count, new_count, changed_count, missing_count, gap_count, returned_count, test_data"


def discovery_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.discovery_runs') IS NOT NULL AND to_regclass('public.discovery_tree_nodes') IS NOT NULL "
                "AND to_regclass('public.discovery_raw_nodes') IS NOT NULL AND to_regclass('public.discovery_audit') IS NOT NULL "
                "AND to_regclass('public.discovery_item_settings') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def find_source_id(cur, source_code: str) -> int | None:
    cur.execute("SELECT source_id FROM data_sources WHERE source_code = %s", (source_code,))
    row = cur.fetchone()
    return row["source_id"] if row else None


def building_source_codes(cur, source_code: str) -> list[str]:
    """The source codes of the Core building of ``source_code`` (itself included), sorted."""
    cur.execute("""SELECT source_code FROM data_sources WHERE building_id = (SELECT building_id FROM data_sources WHERE source_code = %s)
                   ORDER BY source_code""", (source_code,))
    return [r["source_code"] for r in cur.fetchall()]


def lock_discovery_source(cur, source_id: int) -> None:
    """Serialise the runs of one source until the transaction ends, so a run always compares with the one before it."""
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (_LOCK_NAMESPACE, int(source_id) % 2_147_483_647))


def insert_discovery_run(cur, source_id: int, counts: dict[str, int], complete: bool, test_data: bool = False) -> dict[str, Any]:
    """``counts`` keys: nodes, new, returned, changed, missing, gaps. Returns {run_id, created_at}."""
    cur.execute("""INSERT INTO discovery_runs (source_id, complete, node_count, new_count, changed_count, missing_count, gap_count, returned_count, test_data)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING run_id, created_at""",
                (source_id, complete, counts["nodes"], counts["new"], counts["changed"], counts["missing"], counts["gaps"],
                 counts["returned"], test_data))
    return dict(cur.fetchone())


def _labels(cur, node: dict[str, Any]):
    return None if node.get("labels") is None else json_param(cur, dict(node["labels"]))   # unlabelled = SQL NULL, not JSON null


def insert_discovery_nodes(cur, run_id: int, raw_nodes: list[dict[str, Any]], tree_nodes: list[dict[str, Any]]) -> None:
    if raw_nodes:
        cur.executemany(
            """INSERT INTO discovery_raw_nodes (run_id, external_id, parent_external_id, vendor_type, name, path, point_count,
                                                listing_complete, labels) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(run_id, n["external_id"], n["parent_external_id"], n["vendor_type"], n["name"], n["path"], n["point_count"],
              n["listing_complete"], _labels(cur, n)) for n in raw_nodes])
    if tree_nodes:
        cur.executemany(
            """INSERT INTO discovery_tree_nodes (run_id, external_id, parent_external_id, kind, confidence, status, gap_reasons,
                                                 vendor_type, name, path, point_count, labels) VALUES (%s,%s,%s,%s,%s,%s,%s::text[],%s,%s,%s,%s,%s)""",
            [(run_id, n["external_id"], n["parent_external_id"], n["kind"], n["confidence"], n["status"], list(n["gap_reasons"]),
              n["vendor_type"], n["name"], n["path"], n["point_count"], _labels(cur, n)) for n in tree_nodes])


def insert_discovery_audit(cur, run_id: int, entry: dict[str, Any]) -> None:
    cur.execute("INSERT INTO discovery_audit (run_id, actor, action, message, counts) VALUES (%s,%s,%s,%s,%s)",
                (run_id, entry["actor"], entry["action"], entry["message"], json_param(cur, entry["counts"])))


def recent_discovery_runs(cur, source_id: int, limit: int, test_data: bool | None = None) -> list[dict[str, Any]]:
    """Newest first. ``test_data``: None = any run, else only the runs made from that kind of data."""
    cur.execute(f"SELECT {_RUN_COLUMNS} FROM discovery_runs WHERE source_id = %s AND (%s::boolean IS NULL OR test_data = %s) "
                "ORDER BY run_id DESC LIMIT %s", (source_id, test_data, test_data, limit))
    return [dict(r) for r in cur.fetchall()]


def get_discovery_run(cur, source_id: int, run_id: int) -> dict[str, Any] | None:
    """Scoped to the source: a run of another source looks the same as an unknown one."""
    cur.execute(f"SELECT {_RUN_COLUMNS} FROM discovery_runs WHERE source_id = %s AND run_id = %s", (source_id, run_id))
    row = cur.fetchone()
    return dict(row) if row else None


def discovery_raw_nodes(cur, run_id: int) -> list[dict[str, Any]]:
    cur.execute("""SELECT external_id, parent_external_id, vendor_type, name, path, point_count, listing_complete, labels
                   FROM discovery_raw_nodes WHERE run_id = %s ORDER BY external_id""", (run_id,))
    return [dict(r) for r in cur.fetchall()]


def discovery_tree_nodes(cur, run_id: int) -> list[dict[str, Any]]:
    cur.execute("""SELECT external_id, parent_external_id, kind, confidence::float8 AS confidence, status, gap_reasons, vendor_type,
                          name, path, point_count, labels FROM discovery_tree_nodes WHERE run_id = %s ORDER BY external_id""", (run_id,))
    return [dict(r) for r in cur.fetchall()]


def discovery_label_counts(cur, run_id: int) -> tuple[int, int]:
    """(unlabelled tree nodes, building nodes) of one run, missing nodes included."""
    cur.execute("""SELECT count(*) FILTER (WHERE labels IS NULL) AS unlabelled, count(*) FILTER (WHERE labels->>'role' = 'building') AS buildings
                   FROM discovery_tree_nodes WHERE run_id = %s""", (run_id,))
    row = cur.fetchone()
    return row["unlabelled"], row["buildings"]


def discovery_has_system(cur, source_id: int, test_data: bool, run_id: int, system: str) -> bool:
    """Whether an active device of one run has this system (an engineer's stored system wins over the connector's label)."""
    cur.execute("""SELECT EXISTS (SELECT 1 FROM discovery_tree_nodes n LEFT JOIN discovery_item_settings s
                                    ON s.source_id = %s AND s.test_data = %s AND s.external_id = n.external_id
                                  WHERE n.run_id = %s AND n.status = 'active' AND n.labels->>'role' = 'device'
                                    AND COALESCE(s.system, n.labels->>'system') = %s) AS found""", (source_id, test_data, run_id, system))
    return bool(cur.fetchone()["found"])


def discovery_item_settings(cur, source_id: int, test_data: bool) -> list[dict[str, Any]]:
    """Every stored setting of one source and data kind; ``parent_source`` is the parent's source_code."""
    cur.execute("""SELECT s.external_id, p.source_code AS parent_source, s.parent_external_id, s.system, s.safety_confirmed_by, s.assigned_number
                   FROM discovery_item_settings s LEFT JOIN data_sources p ON p.source_id = s.parent_source_id
                   WHERE s.source_id = %s AND s.test_data = %s""", (source_id, test_data))
    return [dict(r) for r in cur.fetchall()]


_SETTINGS = ("parent_source_id", "parent_external_id", "system", "placed_by", "safety_confirmed_by", "assigned_number")
_STAMPS = {"placed_by": "placed_at", "safety_confirmed_by": "safety_confirmed_at"}


def save_discovery_item_setting(cur, source_id: int, test_data: bool, external_id: str, values: dict[str, Any]) -> None:
    """Insert or update the given columns only (names come from the fixed list, never from the caller's text)."""
    cols = [c for c in _SETTINGS if c in values]
    stamps = [_STAMPS[c] for c in cols if c in _STAMPS]
    names = ", ".join(["source_id", "test_data", "external_id", *cols, *stamps])
    marks = ", ".join(["%s"] * (3 + len(cols)) + ["now()"] * len(stamps))
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols + stamps)
    cur.execute(f"INSERT INTO discovery_item_settings ({names}) VALUES ({marks}) ON CONFLICT (source_id, test_data, external_id) DO UPDATE SET {sets}",
                (source_id, test_data, external_id, *(values[c] for c in cols)))


def inventory_nodes(cur, source_id: int, snapshot_pk: int) -> list[dict[str, Any]]:
    """The assets of one stored inventory snapshot as discovery input: id, type, name, parent, location, points held, and
    ``unmapped`` (the device has no Core mapping), and the inventory/1.3 labels. At most ``MAX_INVENTORY_NODES`` rows. Inventory ``metadata`` is not read."""
    cur.execute("""SELECT a.external_id, a.asset_type, a.name, a.parent_external_id, a.location,
                          (SELECT count(*) FROM inventory_snapshot_points p
                            WHERE p.snapshot_pk = a.snapshot_pk AND p.asset_external_id = a.external_id)::int AS point_count,
                          (m.asset_id IS NULL) AS unmapped, a.role, a.system, a.category, a.safety, a.number, a.vendor
                   FROM inventory_snapshot_assets a
                   LEFT JOIN asset_external_ids m ON m.source_id = %s AND m.external_id = a.external_id
                   WHERE a.snapshot_pk = %s ORDER BY a.external_id LIMIT %s""", (source_id, snapshot_pk, MAX_INVENTORY_NODES))
    return [dict(r) for r in cur.fetchall()]
