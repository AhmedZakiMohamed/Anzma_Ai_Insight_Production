"""The Discovery box implementation (private): the engine's pure functions around the DB box's store, one transaction per run."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from time import perf_counter
from typing import Any, Mapping, Sequence

from app.boxes.db import api as db_api
from app.boxes.db.api import OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable
from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.impl import adapter, engine
from app.boxes.discovery.types import STATUS_MISSING, DiscoveryRun, DiscoveryTree, Gap, RawNode, RunDiff, TreeNode

logger = logging.getLogger("anzma.discovery")
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)
EVIDENCE_ORIGINS = ("live_customer_site", "lab_restored_backup")


def _not_found(code: str, message: str) -> DiscoveryError:
    return DiscoveryError(404, code, message)


def _raw(row: dict[str, Any]) -> RawNode:
    return RawNode(row["external_id"], row["parent_external_id"], row["vendor_type"], row["name"], row["path"], row["point_count"],
                   row["listing_complete"])


def _tree(row: dict[str, Any]) -> TreeNode:
    return TreeNode(row["external_id"], row["parent_external_id"], row["kind"], row["confidence"], row["status"], tuple(row["gap_reasons"]),
                    row["vendor_type"], row["name"], row["path"], row["point_count"])


def _run(source_code: str, row: dict[str, Any]) -> DiscoveryRun:
    return DiscoveryRun(row["run_id"], source_code, row["created_at"], row["complete"], row["node_count"], row["new_count"],
                        row["changed_count"], row["missing_count"], row["gap_count"], row["returned_count"])


def _row(node: Any) -> dict[str, Any]:
    return dict(vars(node))


class DiscoveryImpl:
    def __init__(self, db: ConnectionProvider, contract_version: str, inventory_store: Any = None):
        self.db = db
        self._inventory_store = inventory_store   # used by discover_now (step 2b.10) through trusted.store_checked
        self._version = contract_version

    @contextmanager
    def _session(self):
        """(connection, cursor) with the schema checked; a database failure is a typed 503 without driver text. Leaving the
        block without commit rolls back."""
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not db_api.discovery_schema_ready(cur):
                        raise DiscoveryError(503, "DISCOVERY_SCHEMA_NOT_APPLIED", "Apply database migration 027 before using discovery.")
                    yield conn, cur
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("discovery database error: %s", type(exc).__name__)
            raise DiscoveryError(503, "SERVICE_UNAVAILABLE", "The database is unavailable.") from None

    @staticmethod
    def _source_id(cur, source_code: str) -> int:
        source_id = db_api.find_source_id(cur, source_code) if isinstance(source_code, str) and 1 <= len(source_code) <= 64 else None
        if source_id is None:
            raise _not_found("SOURCE_NOT_FOUND", "The source was not found.")
        return source_id

    def _store(self, conn, cur, source_id: int, source_code: str, nodes: Sequence[RawNode],
               unmapped_points: Mapping[str, int] | None) -> DiscoveryRun:
        engine.validate_nodes(nodes)
        db_api.lock_discovery_source(cur, source_id)
        previous = db_api.recent_discovery_runs(cur, source_id, 1)
        before = [_raw(r) for r in db_api.discovery_raw_nodes(cur, previous[0]["run_id"])] if previous else []
        earlier = [_tree(r) for r in db_api.discovery_tree_nodes(cur, previous[0]["run_id"])] if previous else []
        tree = engine.carry_missing(engine.build_tree(nodes, unmapped_points), earlier)
        diff = engine.diff_nodes(before, nodes, {n.external_id for n in earlier if n.status == STATUS_MISSING})
        counts = engine.run_counts(tree, diff, complete=all(n.listing_complete for n in nodes))
        made = db_api.insert_discovery_run(cur, source_id, counts, counts["complete"])
        db_api.insert_discovery_nodes(cur, made["run_id"], [_row(n) for n in nodes], [_row(n) for n in tree])
        db_api.insert_discovery_audit(cur, made["run_id"], engine.audit_entry(made["run_id"], counts))
        conn.commit()
        engine.log_run(made["run_id"], counts)
        return DiscoveryRun(made["run_id"], source_code, made["created_at"], counts["complete"], counts["nodes"], counts["new"],
                            counts["changed"], counts["missing"], counts["gaps"], counts["returned"])

    def run_discovery_from_nodes(self, source_code, nodes, *, unmapped_points=None) -> DiscoveryRun:
        engine.validate_nodes(nodes)   # refuse bad input before any connection is opened
        with self._session() as (conn, cur):
            return self._store(conn, cur, self._source_id(cur, source_code), source_code, nodes, unmapped_points)

    def run_discovery_from_inventory(self, source_code, *, evidence_origin="live_customer_site") -> DiscoveryRun:
        if evidence_origin not in EVIDENCE_ORIGINS:
            raise DiscoveryError(422, "EVIDENCE_ORIGIN_INVALID", "evidence_origin must be live_customer_site or lab_restored_backup.")
        with self._session() as (conn, cur):
            source_id = self._source_id(cur, source_code)
            snap = db_api.latest_snapshot(cur, source_id, evidence_origin)
            if snap is None:
                raise _not_found("NO_INVENTORY", "The source has no stored inventory snapshot.")
            nodes, unmapped = adapter.nodes_from_inventory(db_api.inventory_nodes(cur, source_id, snap["snapshot_pk"]),
                                                           complete=snap["complete"])
            return self._store(conn, cur, source_id, source_code, nodes, unmapped)

    def latest_tree(self, source_code) -> DiscoveryTree:
        with self._session() as (_, cur):
            runs = db_api.recent_discovery_runs(cur, self._source_id(cur, source_code), 1)
            if not runs:
                raise _not_found("NO_DISCOVERY_RUN", "The source has no discovery run yet.")
            return DiscoveryTree(_run(source_code, runs[0]), tuple(_tree(r) for r in db_api.discovery_tree_nodes(cur, runs[0]["run_id"])))

    def diff_runs(self, source_code, base_run_id=None, other_run_id=None) -> RunDiff:
        if (base_run_id is None) != (other_run_id is None):
            raise DiscoveryError(422, "RUN_SELECTION_INVALID", "Give both run ids or neither.")
        with self._session() as (_, cur):
            source_id = self._source_id(cur, source_code)
            if base_run_id is None:
                runs = db_api.recent_discovery_runs(cur, source_id, 2)
                if len(runs) < 2:
                    raise _not_found("NO_DISCOVERY_RUN", "Two runs are needed to compare.")
                base_run_id, other_run_id = runs[1]["run_id"], runs[0]["run_id"]
            for run_id in (base_run_id, other_run_id):
                if db_api.get_discovery_run(cur, source_id, run_id) is None:
                    raise _not_found("RUN_NOT_FOUND", "The run was not found.")
            gone = {r["external_id"] for r in db_api.discovery_tree_nodes(cur, base_run_id) if r["status"] == STATUS_MISSING}
            return engine.diff_nodes([_raw(r) for r in db_api.discovery_raw_nodes(cur, base_run_id)],
                                     [_raw(r) for r in db_api.discovery_raw_nodes(cur, other_run_id)], gone)

    def gaps(self, source_code) -> list[Gap]:
        return engine.gap_list(self.latest_tree(source_code).nodes)

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the discovery schema (027)."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    ready = db_api.discovery_schema_ready(cur)
            finally:
                conn.close()
            check = {"name": "schema", "ok": ready, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "discovery schema applied" if ready else "migration 027 not applied"}
        except Exception as exc:
            check = {"name": "schema", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "discovery", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
