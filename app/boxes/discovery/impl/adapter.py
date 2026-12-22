"""Turns the inventory rows Core already stores into raw nodes. No vendor knowledge: ``asset_type`` is kept as the vendor type."""
from __future__ import annotations

from typing import Any, Sequence

from app.boxes.discovery.types import LABELS, RawNode


def nodes_from_inventory(rows: Sequence[dict[str, Any]], *, complete: bool) -> tuple[list[RawNode], dict[str, int]]:
    """(nodes, unmapped point counts). ``complete`` is the snapshot's flag: a partial snapshot says nothing reliable about any
    node, so every node carries ``listing_complete = False``. A device without a Core mapping has all its points unmapped."""
    # an empty string is "not given": optional fields become None; an empty vendor type becomes "unknown"; an empty external_id still refuses
    nodes = [RawNode(r["external_id"], r["parent_external_id"] or None, r["asset_type"] or "unknown", r["name"] or None,
                     r["location"] or None, r["point_count"], complete,
                     {k: r.get(k) for k in LABELS} if r.get("role") else None) for r in rows]   # no role (1.1 / 1.2) = unlabelled
    return nodes, {r["external_id"]: r["point_count"] for r in rows if r["unmapped"] and r["point_count"] > 0}
