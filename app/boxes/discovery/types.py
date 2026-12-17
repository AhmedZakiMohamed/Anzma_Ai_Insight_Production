"""Data shapes of the Discovery box. Defined here, not imported from the connector SDK: the box never depends on connector code.
``api.py`` re-exports them; other code imports them from ``api`` only."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

MAX_NODES = 50_000            # one run; a larger listing is refused, never cut
MAX_ID_LENGTH = 128           # same bound as the inventory tables (migration 025)
MAX_TEXT_LENGTH = 2048        # vendor_type, name, path
KIND_UNCLASSIFIED = "unclassified"   # slice 1 classifies nothing; slice 3 adds building / floor / system / asset
STATUS_ACTIVE, STATUS_MISSING = "active", "missing"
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


@dataclass(frozen=True)
class DiscoveryTree:
    run: DiscoveryRun
    nodes: tuple[TreeNode, ...]


@dataclass(frozen=True)
class Gap:
    external_id: str
    name: str | None
    path: str | None
    reason: str
