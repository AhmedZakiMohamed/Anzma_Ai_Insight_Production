"""SQL of Discovery classification (migration 029). Cursor functions: they run on the caller's cursor, never commit, return plain data.

Reads of Core are read only (``data_sources.building_id`` and the ``assets`` of one building); nothing here writes ``assets``,
``buildings`` or any mapping. The only DELETE is the retention of old classification runs and their proposals; the discovery
runs and their nodes (migration 027) are never deleted.
"""
from __future__ import annotations

from typing import Any

from app.boxes.db.impl.provider import json_param

MAX_BUILDING_ASSETS = 20_001     # one more than the matching limit: the box refuses a larger building instead of cutting it
_COLUMNS = ("proposal_id", "external_id", "kind", "confidence::float8 AS confidence", "reason", "state", "safety",
            "asset_candidates", "metric_suggestions", "decided_by", "decided_at")
_PROPOSAL = ", ".join(_COLUMNS)


def discovery_class_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.discovery_class_runs') IS NOT NULL AND to_regclass('public.discovery_proposals') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def source_building_id(cur, source_id: int) -> int | None:
    cur.execute("SELECT building_id FROM data_sources WHERE source_id = %s", (source_id,))
    row = cur.fetchone()
    return row["building_id"] if row else None


def building_assets(cur, building_id: int) -> list[dict[str, Any]]:
    """Read only: the Core assets of one building (id, code, name), for equipment matching. At most ``MAX_BUILDING_ASSETS`` rows."""
    cur.execute("""SELECT a.asset_id, a.asset_code, a.name FROM assets a JOIN locations l ON l.location_id = a.location_id
                   WHERE l.building_id = %s ORDER BY a.asset_id LIMIT %s""", (building_id, MAX_BUILDING_ASSETS))
    return [dict(r) for r in cur.fetchall()]


def insert_class_run(cur, source_id: int, run_id: int, building_id: int, multi_building: bool, counts: dict[str, int]) -> dict[str, Any]:
    """``counts`` keys: nodes, auto_approved, needs_review. Returns {class_run_id, created_at}."""
    cur.execute("""INSERT INTO discovery_class_runs (source_id, run_id, building_id, multi_building, node_count, auto_approved_count,
                                                     needs_review_count) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING class_run_id, created_at""",
                (source_id, run_id, building_id, multi_building, counts["nodes"], counts["auto_approved"], counts["needs_review"]))
    return dict(cur.fetchone())


def insert_proposals(cur, class_run_id: int, rows: list[dict[str, Any]]) -> None:
    if rows:
        cur.executemany(
            """INSERT INTO discovery_proposals (class_run_id, external_id, kind, confidence, reason, state, safety, asset_candidates,
                                                metric_suggestions, decided_by, decided_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::text[],%s,%s)""",
            [(class_run_id, r["external_id"], r["kind"], r["confidence"], r["reason"], r["state"], r["safety"],
              json_param(cur, r["asset_candidates"]), list(r["metric_suggestions"]), r.get("decided_by"), r.get("decided_at")) for r in rows])


def decided_proposals(cur, class_run_id: int) -> list[dict[str, Any]]:
    """The approved / rejected proposals of one classification run, so a new run can carry the decisions over."""
    cur.execute("""SELECT external_id, kind, state, decided_by, decided_at FROM discovery_proposals
                   WHERE class_run_id = %s AND state IN ('approved','rejected')""", (class_run_id,))
    return [dict(r) for r in cur.fetchall()]


def latest_class_run(cur, source_id: int, test_data: bool | None = None) -> dict[str, Any] | None:
    cur.execute("""SELECT class_run_id, run_id, created_at, building_id, multi_building, node_count, auto_approved_count, needs_review_count,
                          (SELECT test_data FROM discovery_runs r WHERE r.run_id = discovery_class_runs.run_id) AS test_data
                   FROM discovery_class_runs WHERE source_id = %s
                   AND (%s::boolean IS NULL OR run_id IN (SELECT run_id FROM discovery_runs WHERE test_data = %s))
                   ORDER BY class_run_id DESC LIMIT 1""", (source_id, test_data, test_data))
    row = cur.fetchone()
    return dict(row) if row else None


def class_proposals(cur, class_run_id: int, state: str | None) -> list[dict[str, Any]]:
    cur.execute(f"SELECT {_PROPOSAL} FROM discovery_proposals WHERE class_run_id = %s AND (%s::text IS NULL OR state = %s) ORDER BY external_id",
                (class_run_id, state, state))
    return [dict(r) for r in cur.fetchall()]


def proposal_source_id(cur, proposal_id: int) -> int | None:
    """Plain read (no row lock): the source a proposal belongs to, so the caller can take the source lock BEFORE the proposal lock."""
    cur.execute("SELECT c.source_id FROM discovery_proposals p JOIN discovery_class_runs c USING (class_run_id) WHERE p.proposal_id = %s", (proposal_id,))
    row = cur.fetchone()
    return row["source_id"] if row else None


def lock_proposal(cur, proposal_id: int) -> dict[str, Any] | None:
    """The proposal plus the discovery run it belongs to (for the audit row), locked until the transaction ends."""
    cols = ", ".join("p." + c for c in _COLUMNS)
    cur.execute(f"""SELECT {cols}, p.class_run_id, c.run_id FROM discovery_proposals p JOIN discovery_class_runs c USING (class_run_id)
                    WHERE p.proposal_id = %s FOR UPDATE OF p""", (proposal_id,))
    row = cur.fetchone()
    return dict(row) if row else None


def set_proposal_state(cur, proposal_id: int, state: str, decided_by: int) -> dict[str, Any]:
    """Only a ``needs_review`` proposal changes (the WHERE keeps a second decision from overwriting the first)."""
    cur.execute(f"UPDATE discovery_proposals SET state = %s, decided_by = %s, decided_at = now() WHERE proposal_id = %s AND state = 'needs_review' "
                f"RETURNING {_PROPOSAL}", (state, decided_by, proposal_id))
    row = cur.fetchone()
    return dict(row) if row else {}


def prune_class_runs(cur, source_id: int, keep: int, test_data: bool = False) -> None:
    """Retention: delete classification runs (and their proposals) older than the newest ``keep`` of the source. Nodes are not touched."""
    old = ("SELECT class_run_id FROM discovery_class_runs WHERE source_id = %s AND run_id IN (SELECT run_id FROM discovery_runs WHERE test_data = %s) "
           "ORDER BY class_run_id DESC OFFSET %s")
    cur.execute(f"DELETE FROM discovery_proposals WHERE class_run_id IN ({old})", (source_id, test_data, keep))
    cur.execute(f"DELETE FROM discovery_class_runs WHERE class_run_id IN ({old})", (source_id, test_data, keep))
