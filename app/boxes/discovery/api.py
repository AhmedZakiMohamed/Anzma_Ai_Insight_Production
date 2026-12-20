"""Public contract of the Discovery box (docs/plans/specs/discovery/discovery-box-design.md). The only module other code may import.

Discovery reads what a source system lists (raw nodes), builds and stores the logical tree, compares runs and reports gaps. It never
talks to a vendor and imports no connector code. Slice 1: every node kind is ``unclassified`` (classification is slice 3); there is
no HTTP route and no runtime call yet. Callers authorize: this box applies no user or building scope.

Rules every method keeps: a node that disappears is kept and marked ``missing``, never deleted (``DiscoveryRun.missing_count`` = ALL
nodes currently marked missing; ``RunDiff.missing`` = the nodes that went missing IN that run; a missing node that is listed again
is ``RunDiff.returned``, not new); an incomplete listing is shown as a
gap (``discovery_incomplete``), never hidden; every run writes one audit line "auto-approved by discovery" (counts only).

Typed errors (``errors.DiscoveryError``: status, code): 422 NODES_INVALID / TOO_MANY_NODES / EVIDENCE_ORIGIN_INVALID /
RUN_SELECTION_INVALID, 404 SOURCE_NOT_FOUND / NO_INVENTORY / NO_DISCOVERY_RUN / RUN_NOT_FOUND, 503 DISCOVERY_SCHEMA_NOT_APPLIED /
SERVICE_UNAVAILABLE. Trusted store (2b.8): 422 SNAPSHOT_REJECTED (scope, origin, connector or time check failed; nothing stored).
"""
from __future__ import annotations

from typing import Mapping, Protocol, Sequence

from app.boxes.db.api import ConnectionProvider
from app.boxes.discovery.errors import DiscoveryError  # noqa: F401  (re-exported)
from app.boxes.discovery.types import (GAP_REASONS, KIND_UNCLASSIFIED, MAX_NODES, DiscoveryRun,  # noqa: F401  (re-exported)
                                       DiscoveryTree, Gap, RawNode, RunDiff, TreeNode)

CONTRACT_VERSION = "1.1.0"   # 1.1.0: every gap reason is stored per node (gaps() returns one Gap per node and reason), RunDiff.returned and DiscoveryRun.returned_count (MINOR, additive). 1.0.0: run_discovery_from_nodes / run_discovery_from_inventory / latest_tree / diff_runs / gaps (slice 1, migration 027)


class InventoryStore(Protocol):
    """Port for storing a fetched inventory snapshot; the Container passes the Ingestion trusted store (Discovery never imports that box)."""

    def store(self, source_code: str, body: dict) -> object: ...


class DiscoveryAPI(Protocol):
    def run_discovery_from_nodes(self, source_code: str, nodes: Sequence[RawNode], *,
                                 unmapped_points: Mapping[str, int] | None = None) -> DiscoveryRun:
        """Build the tree of ``nodes`` for one source, compare it with that source's previous run (the first run: everything is
        new), carry earlier nodes that are now absent as ``missing``, store the run and its audit line in one transaction.
        ``unmapped_points`` (external_id -> unmapped point count) is optional; without it no ``unmapped_points`` gap is reported.
        Raises DiscoveryError (422 NODES_INVALID / TOO_MANY_NODES, 404 SOURCE_NOT_FOUND, 503)."""

    def run_discovery_from_inventory(self, source_code: str, *, evidence_origin: str = "live_customer_site") -> DiscoveryRun:
        """Same, with the nodes taken from the newest inventory snapshot Core already stores for the source (its assets, their
        points counted, their Core mapping checked). A snapshot that is not complete marks every node ``discovery_incomplete``.
        Raises DiscoveryError (422 EVIDENCE_ORIGIN_INVALID, 404 SOURCE_NOT_FOUND / NO_INVENTORY, 503, and the above)."""

    def latest_tree(self, source_code: str) -> DiscoveryTree:
        """The newest run's full tree (active and missing nodes), by external_id. Raises DiscoveryError (404 NO_DISCOVERY_RUN)."""

    def diff_runs(self, source_code: str, base_run_id: int | None = None, other_run_id: int | None = None) -> RunDiff:
        """New / returned / changed / missing between two runs of the source (``other`` against ``base``; ``returned`` = marked missing
        in ``base``, listed in ``other``). Both None = the two newest runs;
        giving only one is 422 RUN_SELECTION_INVALID. Raises DiscoveryError (404 NO_DISCOVERY_RUN when fewer than two runs exist,
        404 RUN_NOT_FOUND for an unknown run or one of another source)."""

    def gaps(self, source_code: str) -> list[Gap]:
        """One Gap per (active node, reason) of the newest run: a node stores every reason that applies (``GAP_REASONS`` order; an
        incomplete listing never claims ``no_data``). Missing nodes are reported by their status and by ``diff_runs``. Raises DiscoveryError (404 NO_DISCOVERY_RUN)."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "discovery", "status", "contract_version", "checks"}."""


def discovery_box(db: ConnectionProvider, *, inventory_store: InventoryStore | None = None) -> DiscoveryAPI:
    """The real implementation over the operational connections. ``inventory_store`` is the trusted store port (slice 2b)."""
    from app.boxes.discovery.impl.box import DiscoveryImpl   # lazy: impl imports api.py
    return DiscoveryImpl(db, CONTRACT_VERSION, inventory_store)
