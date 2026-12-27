"""Public contract of the Discovery box (docs/plans/specs/discovery/discovery-box-design.md). The only module other code may import.

Discovery reads what a source system lists (raw nodes), builds and stores the logical tree, compares runs and reports gaps. It never
talks to a vendor and imports no connector code. Every node is stored ``unclassified``: what it is comes only from the connector's labels,
never from its name or type. The HTTP routes are app/api/discovery_api.py. Callers authorize: this box applies no user or building scope.

Rules every method keeps: a node that disappears from a complete listing is kept and marked ``missing``, never deleted; an
incomplete listing marks nothing missing, and a node it does not list keeps its earlier status (``DiscoveryRun.missing_count`` = ALL
nodes currently marked missing; ``RunDiff.missing`` = the nodes that went missing IN that run; a missing node that is listed again
is ``RunDiff.returned``, not new); an incomplete listing is shown as a
gap (``discovery_incomplete``), never hidden; every run writes one audit line "auto-approved by discovery" (counts only).

Typed errors (``errors.DiscoveryError``: status, code): 422 NODES_INVALID / TOO_MANY_NODES / EVIDENCE_ORIGIN_INVALID /
RUN_SELECTION_INVALID / VIEW_INVALID, 404 SOURCE_NOT_FOUND / NO_INVENTORY / NO_DISCOVERY_RUN / RUN_NOT_FOUND, 503 DISCOVERY_SCHEMA_NOT_APPLIED /
SERVICE_UNAVAILABLE. Trusted store (2b.8): 422 SNAPSHOT_REJECTED (scope, origin, connector or time check failed; nothing stored).
discover_now (2b.10): 404 SOURCE_NOT_MAPPED, 503 RUNTIME_NOT_CONFIGURED, 502 DISCOVERY_FAILED (``reason``), 409 DISCOVERY_IN_PROGRESS, 403 SOURCE_DISABLED.
"""
from __future__ import annotations

from typing import Mapping, Protocol, Sequence

from app.boxes.db.api import ConnectionProvider
from app.boxes.config.api import DiscoverySettings
from app.boxes.discovery.errors import DiscoveryError, GatewayError  # noqa: F401  (re-exported)
from app.boxes.discovery.types import (GAP_REASONS, KIND_UNCLASSIFIED, MAX_NODES, ROLES,  # noqa: F401  (re-exported)
                                       DiscoveryRun, DiscoveryState, DiscoveryTree, Gap, RawNode, RunDiff, SourceHealth, TreeNode)

CONTRACT_VERSION = "2.2.0"   # 2.2.0: the asset_sync port also needs replay_unresolved, called after a run or placement (MINOR). 2.1.0: create_assets and discovery_box(asset_sync=): assets after a run or placement, off unless the port is passed (MINOR, additive). 2.0.0: the word list and review are gone: classify_latest, latest_classification, proposals, decide, their types and SourceHealth.classification removed; confirmed_safety added (MAJOR, connector-labels stage 6). 1.10.0: site_tree / place_item / confirm_safety and node labels (migration 033); single_building_run is decided by the labels and source_health no longer needs a classification (documented-behaviour change; MINOR). 1.9.0: discovery_box(accept_test_data=) lets a test install discover data marked lab_restored_backup (off by default; MINOR, additive). 1.8.0: single_building_run (which run a caller of one building may read; MINOR, additive). 1.7.0: a strong safety item is auto_approved (flag and audit line kept; owner decision 2026-12-21, documented-behaviour change, MINOR). 1.6.0: source_health (the one healthy rule, moved out of the gaps route; MINOR, additive). 1.5.0: latest_classification (which discovery run the newest classification was made from; slice 4; MINOR, additive). 1.4.0: latest_tree(view=) physical | logical, DiscoveryTree.view, discover_now classifies after a success (3.6 to 3.8, no migration; MINOR, additive). 1.3.0: discover_now / discovery_state / sources_due / run_due (slice 2b, in-memory state, no migration; MINOR, additive). 1.2.0: classify_latest / proposals / decide (slice 3, migration 029; MINOR, additive). 1.1.0: every gap reason is stored per node (gaps() returns one Gap per node and reason), RunDiff.returned and DiscoveryRun.returned_count (MINOR, additive). 1.0.0: run_discovery_from_nodes / run_discovery_from_inventory / latest_tree / diff_runs / gaps (slice 1, migration 027)


class InventoryStore(Protocol):
    """Port for storing a fetched inventory snapshot; the Container passes the Ingestion trusted store (Discovery never imports that box)."""

    def store(self, source_code: str, body: dict) -> object: ...


class ConnectorGateway(Protocol):
    """Port to the connector runtime: one blocking read that returns the inventory/1.2 snapshot of one instance. Raises
    ``GatewayError`` (fixed ``code``, ``retry`` class, ``retry_after`` for 429); never carries runtime or vendor text."""

    def discover(self, instance_id: str) -> dict: ...


def http_connector_gateway(settings: DiscoverySettings) -> ConnectorGateway | None:
    """The HTTP gateway for the configured runtime, or None when discovery is not configured (no runtime URL)."""
    if not settings.runtime_url:
        return None
    from app.boxes.discovery.impl.gateway import HttpConnectorGateway   # lazy: impl imports api.py
    return HttpConnectorGateway(settings)


class AssetSync(Protocol):
    """Port for creating Core assets; the Container passes Ingestion's ``asset_sync`` (Discovery never imports that box)."""

    def sync_assets(self, source_code: str, devices: Sequence[dict], *, test_data: bool, user_id: int | None = None) -> dict: ...

    def replay_unresolved(self, source_code: str, *, accept_test_data: bool) -> dict: ...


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

    def latest_tree(self, source_code: str, view: str = "physical") -> DiscoveryTree:
        """The newest run's full tree (active and missing nodes), by external_id. ``view``: ``physical`` (the stored parent tree) or ``logical``
        (the same nodes plus a derived ``source:<code>`` root; a node with no trustworthy link sits under a derived ``unlinked`` group; no link is
        invented, see the design doc). Raises DiscoveryError (404 NO_DISCOVERY_RUN, 422 VIEW_INVALID)."""

    def diff_runs(self, source_code: str, base_run_id: int | None = None, other_run_id: int | None = None) -> RunDiff:
        """New / returned / changed / missing between two runs of the source (``other`` against ``base``; ``returned`` = marked missing
        in ``base``, listed in ``other``). Both None = the two newest runs;
        giving only one is 422 RUN_SELECTION_INVALID. Raises DiscoveryError (404 NO_DISCOVERY_RUN when fewer than two runs exist,
        404 RUN_NOT_FOUND for an unknown run or one of another source)."""

    def gaps(self, source_code: str) -> list[Gap]:
        """One Gap per (active node, reason) of the newest run: a node stores every reason that applies (``GAP_REASONS`` order; an
        incomplete listing never claims ``no_data``). Missing nodes are reported by their status and by ``diff_runs``. Raises DiscoveryError (404 NO_DISCOVERY_RUN)."""

    def single_building_run(self, source_code: str) -> int | None:
        """The one rule for showing a source to a caller who does not hold every building: the newest discovery run's id when EVERY node
        of it is labelled and at most one node (missing ones counted) has role ``building``, else None (never ran, unlabelled or
        multi-building: hide the source). No classification involved. One cheap read, no nodes. Check it again after reading. Raises
        DiscoveryError (404 SOURCE_NOT_FOUND, 503)."""

    def site_tree(self, source_codes: Sequence[str]) -> dict:
        """The merged tree of the newest visible run of each source (all in ONE Core building; the CALLER scopes them): plain data
        {test_data, sources[{source_code, run_id (None = never ran), created_at, complete, test_data}], buildings[{number, names, items,
        floors[{number, names, items, room_count, device_count, devices_per_system, rooms[{name, items, systems}], systems[{name,
        devices}]}]}], systems[{name, device_count, vendors}], needs_placing[item + role, reason], unlabelled[item]}. ``item``:
        {source_code, external_id, name, status, number, number_assigned, system, vendor, safety, safety_confirmed}. Every name is
        untrusted text; no path. Missing items are listed and not counted. Raises DiscoveryError (404 SOURCE_NOT_FOUND, 422
        SITE_TOO_LARGE when the runs together hold more than MAX_NODES items, 503)."""

    def place_item(self, source_code: str, external_id: str, user_id: int, *, site_sources: Sequence[str],
                   parent_source: str | None = None, parent_external_id: str | None = None, system: str | None = None,
                   confirmed: Mapping[str, int] | None = None) -> dict:
        """An engineer's placement: ``parent`` is an active floor or room (a room goes to a floor) of one of ``site_sources`` (the sources
        of the same Core building the caller may see; default parent source = the item's own), ``system`` a system text already in that
        building. Parent and system count only from runs with the same ``test_data`` as the item's. ``confirmed`` (source -> run id, for a
        caller who does not hold every building): every source read is re-checked under the lock; one that is missing from it or has a
        newer run is 404 SOURCE_NOT_FOUND. The reply names no parent outside ``site_sources`` and the item's source. Stored per source,
        data kind and external_id, wins over the connector, survives rediscovery, audited. Applies no permission or scope. Raises DiscoveryError (404 SOURCE_NOT_FOUND / ITEM_NOT_FOUND, 409 ITEM_NOT_PLACEABLE / PARENT_INVALID,
        422 NOTHING_TO_CHANGE / PLACEMENT_INVALID / SYSTEM_UNKNOWN / DECIDED_BY_INVALID, 503)."""

    def create_assets(self, source_code: str, *, user_id: int | None = None) -> dict:
        """Create or update the Core assets of every source in ``source_code``'s building (who qualifies: all of them together;
        writes: one sync per source, with that source's run's test_data; one call at a time in this process). Runs by itself after a run and after ``place_item`` when
        the box has an ``asset_sync``; then a failure is logged and never reaches the caller. Returns {sources: [{source_code,
        run_id, test_data, error, counts}], devices: [{source_code, external_id, outcome, reason, device}]}; outcome: the sync's
        (created / updated / unchanged / skipped / refused), not_linked (did not qualify) or not_tried (an earlier source hit an
        unavailable database). Applies no permission or scope. Raises DiscoveryError (503 ASSET_CREATION_OFF / SERVICE_UNAVAILABLE,
        404 SOURCE_NOT_FOUND, 422 SITE_TOO_LARGE)."""

    def confirm_safety(self, source_code: str, external_id: str, user_id: int, *, confirmed: Mapping[str, int] | None = None) -> dict:
        """Record that a person checked one safety item; audited. Raises DiscoveryError (404 ITEM_NOT_FOUND, 422 NOTHING_TO_CHANGE when
        the item is not flagged or already confirmed, 503)."""

    def discover_now(self, source_code: str) -> DiscoveryRun:
        """ONE blocking attempt (up to the runtime walk limit; never call it from a request thread that must answer fast): the gateway walks
        the source, the snapshot passes the four trusted-path checks and the trusted Ingestion store, then ``run_discovery_from_inventory``
        builds the tree. If the store fails after a fetch the copy is kept in memory and the next attempt stores it without walking again.
        Records the outcome in ``discovery_state``: a retry-class failure waits 5 minutes (a 429 Retry-After wins if longer, cap 15 min);
        a stop-class failure waits for an explicit call; TIMEOUT / SOURCE_ERROR stop after 3 in a row; an incomplete tree is retried once
        after 1 hour. Raises DiscoveryError (404 SOURCE_NOT_MAPPED, 503 RUNTIME_NOT_CONFIGURED, 502 DISCOVERY_FAILED with ``reason`` = the fixed
        gateway code, 409 DISCOVERY_IN_PROGRESS, 422 SNAPSHOT_REJECTED, 404 SOURCE_NOT_FOUND, 403 SOURCE_DISABLED, and the run errors)."""

    def discovery_state(self, source_code: str) -> DiscoveryState:
        """Plain data, never raises. ``ok`` only after a success in THIS process with no incomplete node; after a Core restart a source with a
        run is ``unverified`` (no refresh walk at start); a source with no run is never ``ok``; ``failed`` and ``retrying`` carry the fixed
        ``last_error_code``. The previous tree stays readable through ``latest_tree``."""

    def source_health(self, source_code: str) -> SourceHealth:
        """The single ``healthy`` rule: never_run / retrying / failed / unverified are never healthy; ``ok`` with an incomplete newest run is not
        healthy. A source
        that never ran answers healthy False, run None (no error); a state read that fails counts as ``unverified``. Raises DiscoveryError
        (404 SOURCE_NOT_FOUND, 503) for the other reads."""

    def sources_due(self) -> list[str]:
        """Mapped sources that need an attempt now: no run yet (even with the runtime down) or a scheduled retry whose time has come.
        Not yet selected: a source whose runtime was restarted after its newest run (the discovery token has no status view)."""

    def run_due(self) -> dict[str, str]:
        """One tick of the periodic trigger: ``discover_now`` for each due source, one at a time; returns source -> "ok" or the fixed code.
        Blocking: call it from a worker thread."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "discovery", "status", "contract_version", "checks"}. ``degraded`` while a source is retrying or failed."""


def confirmed_safety(box: DiscoveryAPI, source_code: str, run_id: int, nodes: Sequence[TreeNode]) -> set[str]:
    """The external_ids of run ``run_id`` whose safety flag a person confirmed, read from ``site_tree``. Fail safe: when that cannot be
    told (unreadable, or a newer run landed) nothing counts as checked."""
    if not any((n.labels or {}).get("safety") is True for n in nodes):
        return set()
    try:
        site = box.site_tree([source_code])
    except DiscoveryError:
        return set()
    if not any(s["run_id"] == run_id for s in site["sources"]):
        return set()
    found, todo = set(), [site]
    while todo:   # items sit at several depths of the tree and in needs_placing / unlabelled
        value = todo.pop()
        if isinstance(value, dict):
            if value.get("safety_confirmed") is True:
                found.add(value["external_id"])
            todo.extend(value.values())
        elif isinstance(value, list):
            todo.extend(value)
    return found


def discovery_box(db: ConnectionProvider, *, inventory_store: InventoryStore | None = None,
                  gateway: ConnectorGateway | None = None, source_map: Sequence[tuple[str, str, str]] = (),
                  accept_test_data: bool = False, asset_sync: AssetSync | None = None) -> DiscoveryAPI:
    """The real implementation over the operational connections. ``inventory_store`` and ``gateway`` are the slice 2b ports (None =
    that link is not configured); ``source_map`` is (source_code, instance_id, connector_id) triples. ``asset_sync`` None = no run or
    placement writes Core (the switch ANZMA_DISCOVERY_CREATE_ASSETS is off)."""
    from app.boxes.discovery.impl.box import DiscoveryImpl   # lazy: impl imports api.py
    return DiscoveryImpl(db, CONTRACT_VERSION, inventory_store, gateway, source_map, accept_test_data, asset_sync)
