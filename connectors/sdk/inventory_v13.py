"""inventory/1.3: ADDITIVE over 1.2. The raw tree, with the connector's own labels on every node (``inventory_v12.py`` and
``inventory_v11.py`` are unchanged and still readable).

Owner direction 2026-12-22: the connector understands its source, so IT says what each node is and which system it belongs
to; Core does not guess. ``role`` is required (``other`` when the source says nothing); the rest are None when unknown,
never invented. Labels are inside ``content_hash``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Mapping

from .inventory import _fail
from .inventory_v12 import ExternalNode, InventorySnapshotV12, _node_mapping
from .inventory_v11 import compute_content_hash

CONTRACT_VERSION = "inventory/1.3"
ROLES = ("building", "floor", "room", "device", "other")
CATEGORIES = ("HVAC", "NETWORKING", "ACCESS_CONTROL", "CCTV", "FIRE_ALARM")   # only when the connector is sure
LABELS = ("role", "system", "category", "safety", "number", "vendor")
TEXT_LABELS = ("system", "number", "vendor")   # system / vendor: the source's own words; number: its building or floor number
MAX_LABEL_LENGTH = 128


@dataclass(frozen=True, kw_only=True)
class LabelledNode(ExternalNode):
    role: str
    system: str | None = None
    category: str | None = None
    safety: bool | None = None
    number: str | None = None
    vendor: str | None = None


def _labelled_mapping(n: LabelledNode) -> dict[str, Any]:
    return {**_node_mapping(n), **{name: getattr(n, name) for name in LABELS}}


def _check_labels(assets: Any) -> None:
    if not isinstance(assets, tuple) or not all(isinstance(a, LabelledNode) for a in assets):
        _fail("assets must be LabelledNode records")
    for a in assets:
        if a.role not in ROLES:
            _fail(f"role must be one of {ROLES}")
        if a.category is not None and a.category not in CATEGORIES:
            _fail(f"category must be one of {CATEGORIES} or null")
        if a.safety is not None and not isinstance(a.safety, bool):
            _fail("safety must be a boolean or null")
        for name in TEXT_LABELS:
            value = getattr(a, name)
            if value is not None and not (isinstance(value, str) and value.strip() and value.isprintable()
                                          and len(value) <= MAX_LABEL_LENGTH):
                _fail(f"{name} must be printable text of at most {MAX_LABEL_LENGTH} characters, or null")


def _hash(**kw: Any) -> str:
    return compute_content_hash(contract_version=CONTRACT_VERSION, asset_map=_labelled_mapping, **kw)


@dataclass(frozen=True)
class InventorySnapshotV13(InventorySnapshotV12):
    _LABEL: ClassVar[str] = CONTRACT_VERSION
    _asset_cls: ClassVar[type] = LabelledNode
    _asset_map = staticmethod(_labelled_mapping)
    _hash = staticmethod(_hash)

    def __post_init__(self) -> None:
        _check_labels(self.assets)
        super().__post_init__()

    @classmethod
    def build(cls, **kw: Any) -> "InventorySnapshotV13":
        _check_labels(kw.get("assets", ()))   # build hashes before it constructs
        return super().build(**kw)
