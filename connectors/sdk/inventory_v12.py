"""inventory/1.2: ADDITIVE over 1.1. ``inventory/1.1`` (``inventory_v11.py``) is unchanged and still readable.

1.2 carries the RAW TREE: ``assets`` lists every node the vendor system listed, value-holders AND folders/containers, as
``ExternalNode`` records. A connector only translates: ``asset_type`` is the unmodified VENDOR type, ``parent_external_id`` the
nearest listed container, ``location`` the path of its ancestors. A 1.2 connector never says what a node IS (building,
floor, system, device); ``inventory/1.3`` (``inventory_v13.py``) adds those labels.

The one new field is ``holds_points`` (required boolean, inside ``content_hash``): the vendor reported value items directly
inside this node. It is a fact about the listing, not a classification. Extra rule: a point may reference only a node with
``holds_points = True``. Everything else (ids, parents, cycles, coverage, complete, hash rules) is the 1.1 rule, reused.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Mapping

from .contracts import ExternalAsset
from .inventory import InventorySnapshot, _asset_mapping, _fail
from .inventory_v11 import CONTRACT_VERSION as CONTRACT_VERSION_1_1
from .inventory_v11 import InventorySnapshotV11, compute_content_hash, parse_inventory_snapshot

CONTRACT_VERSION = "inventory/1.2"
MAX_ASSETS = 50_000   # Core's cap (it must not import this module; tests/contract keeps the two equal). Folders count. 1.1 is unchecked, as before.


@dataclass(frozen=True, kw_only=True)
class ExternalNode(ExternalAsset):
    """One raw tree node. ``holds_points`` has no default: a connector must state it, never rely on a guess."""
    holds_points: bool


def _node_mapping(n: ExternalNode) -> dict[str, Any]:
    return {**_asset_mapping(n), "holds_points": n.holds_points}


def _check_nodes(assets: Any) -> None:
    if not isinstance(assets, tuple) or not all(isinstance(a, ExternalNode) and isinstance(a.holds_points, bool) for a in assets):
        _fail("assets must be ExternalNode records with a boolean holds_points")
    if len(assets) > MAX_ASSETS:
        _fail(f"a raw tree may list at most {MAX_ASSETS} nodes (folders count)")


def _hash(**kw: Any) -> str:
    return compute_content_hash(contract_version=CONTRACT_VERSION, asset_map=_node_mapping, **kw)


@dataclass(frozen=True)
class InventorySnapshotV12(InventorySnapshotV11):
    _LABEL: ClassVar[str] = CONTRACT_VERSION
    _asset_cls: ClassVar[type] = ExternalNode
    _asset_map = staticmethod(_node_mapping)
    _hash = staticmethod(_hash)

    def __post_init__(self) -> None:
        _check_nodes(self.assets)            # before the 1.1 checks: they hash the nodes, which needs holds_points
        super().__post_init__()
        holders = {a.external_id for a in self.assets if a.holds_points}
        if any(p.asset_external_id not in holders for p in self.points):
            _fail("a point may reference only a node with holds_points = true")

    @classmethod
    def build(cls, **kw: Any) -> "InventorySnapshotV12":
        _check_nodes(kw.get("assets", ()))   # same reason: build hashes before it constructs
        return super().build(**kw)


def parse_snapshot(value: Mapping[str, Any]) -> InventorySnapshot | InventorySnapshotV11 | InventorySnapshotV12:
    """Read a snapshot of ANY supported version (1.0 to 1.3), strictly, by ``contract_version``."""
    from .inventory_v13 import CONTRACT_VERSION as VERSION_1_3, InventorySnapshotV13   # 1.3 builds on this module
    if isinstance(value, Mapping) and value.get("contract_version") == VERSION_1_3:
        return InventorySnapshotV13.from_mapping(value)
    if isinstance(value, Mapping) and value.get("contract_version") == CONTRACT_VERSION:
        return InventorySnapshotV12.from_mapping(value)
    return parse_inventory_snapshot(value)
