"""Data shapes of the Discovery box. Defined here, not imported from the connector SDK: the box never depends on connector code.
``api.py`` re-exports them; other code imports them from ``api`` only."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

MAX_NODES = 50_000            # one run; a larger listing is refused, never cut
MAX_ID_LENGTH = 128           # same bound as the inventory tables (migration 025)
MAX_TEXT_LENGTH = 2048        # vendor_type, name, path
KIND_UNCLASSIFIED = "unclassified"   # the stored kind of every node: Discovery copies labels and infers nothing
KIND_SOURCE = "source"
VIEWS = ("physical", "logical")      # latest_tree views; physical is the default
STATUS_ACTIVE, STATUS_MISSING = "active", "missing"
# The connector's own labels on a node (inventory/1.3); copied, never inferred. None on a node = unlabelled.
LABELS = ("role", "system", "category", "safety", "number", "vendor")
ROLES = ("building", "floor", "room", "device", "other")
MAX_LABEL_LENGTH = 128
# Gap reasons. A node stores EVERY reason that applies, in this order.
GAP_REASONS = ("orphan_parent_missing", "parent_cycle", "discovery_incomplete", "no_data", "unmapped_points")


@dataclass(frozen=True)
class RawNode:
    """One node exactly as the source system lists it (a folder or a value holder)."""
    external_id: str
    parent_external_id: str | None
    vendor_type: str
    name: str | None
    path: str | None
    point_count: int                  # points held directly by this node
    listing_complete: bool = True     # False: the vendor listing for this node was partial or failed
    labels: Mapping[str, Any] | None = None   # LABELS keys


@dataclass(frozen=True)
class TreeNode:
    external_id: str
    parent_external_id: str | None    # effective parent: None for a root, an orphan or a node whose cycle was cut
    kind: str
    confidence: float
    status: str                       # active | missing (missing = seen in an earlier run, absent now, kept)
    gap_reasons: tuple[str, ...]      # every reason that applies, in GAP_REASONS order; () = no gap
    vendor_type: str
    name: str | None
    path: str | None
    point_count: int
    labels: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class RunDiff:
    new: tuple[str, ...]
    changed: tuple[str, ...]
    missing: tuple[str, ...]          # went missing in this run: listed before, not listed now
    returned: tuple[str, ...] = ()    # was marked missing before, listed again now (not counted as new)


@dataclass(frozen=True)
class DiscoveryRun:
    run_id: int
    source_code: str
    created_at: datetime
    complete: bool
    node_count: int
    new_count: int
    changed_count: int
    missing_count: int                # ALL nodes currently marked missing (not only the ones that went missing in this run)
    gap_count: int                    # (node, reason) pairs
    returned_count: int = 0
    test_data: bool = False           # made from test data, not a customer site: every reader says so


@dataclass(frozen=True)
class DiscoveryTree:
    run: DiscoveryRun
    nodes: tuple[TreeNode, ...]
    view: str = "physical"            # physical | logical (logical adds a derived source node and maybe an "unlinked" group)


@dataclass(frozen=True)
class Gap:
    external_id: str
    name: str | None
    path: str | None
    reason: str


@dataclass(frozen=True)
class DiscoveryState:
    """Where discovery of one source stands (memory of this process plus whether a run exists). ``status``: never_run | retrying |
    failed | unverified | ok. ``last_error_code`` is a fixed token (a gateway code, a Discovery code, or INCOMPLETE)."""
    status: str
    last_run_id: int | None
    last_good_run_at: datetime | None
    last_attempt_at: datetime | None
    next_attempt_at: datetime | None
    last_error_code: str | None
    attempts: int                     # consecutive failed attempts with the same code


@dataclass(frozen=True)
class SourceHealth:
    """The one health answer of a source. ``healthy`` only when ``discovery.status`` is ok AND the newest run is complete.
    ``run`` is None for a source that never ran."""
    discovery: DiscoveryState
    healthy: bool
    run: DiscoveryRun | None
