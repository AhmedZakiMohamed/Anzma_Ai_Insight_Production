"""Who qualifies to become a Core asset (docs/plans/specs/charts/design.md): a pure function over ``build_site``'s inputs.

The floor, room and building of a device come from ``build_site`` itself (placements, matching, duplicate numbers), so the sync and
the tree on screen agree. Nothing is guessed: a device that lacks something gets one fixed reason.
"""
from __future__ import annotations

import re
from typing import Collection, Sequence

from app.boxes.config.api import SYSTEM_CODES
from app.boxes.discovery.impl.site import build_site
from app.boxes.discovery.types import STATUS_ACTIVE, TreeNode

_WHOLE = re.compile(r"[0-9]{1,4}")   # no basements yet (undecided): "-1" is not linked


def _client_number(group: dict) -> str | None:
    """The number of a building or floor group when the client gave it (an Anzma-assigned one does not count)."""
    return group["number"] if any(i["number"] and not i["number_assigned"] for i in group["items"]) else None


def _sync_accepts(node: TreeNode, room: str | None) -> bool:
    """The text rules of ``sync_assets`` a run does not already guarantee: printable, and a room of at most 128 characters."""
    return (len(room or "") <= 128 and all((v or "").isprintable() for v in (node.external_id, node.name, node.vendor_type, room)))


def _places(sources) -> dict:
    """(source_code, external_id) of every device under a floor -> (building number, floor number, room name, held by a many-building source)."""
    # build_site keeps a device without a system out of the floors, and no system is needed here: give every node a stand-in
    stand_in = [(code, nodes, {**rows, **{n.external_id: {**rows.get(n.external_id, {}), "system": "-"} for n in nodes}})
                for code, nodes, rows in sources]
    # per source, missing buildings counted too
    listed = {code: sum((n.labels or {}).get("role") == "building" for n in nodes) for code, nodes, _ in sources}
    found = {}
    for building in build_site(stand_in)["buildings"]:
        number = _client_number(building)
        for floor in building["floors"]:
            # a floor holding anything of a source that lists several buildings is not linked: a one-building user must gain nothing
            held = [*floor["items"], *(i for r in floor["rooms"] for i in r["items"]),
                    *(d for part in (floor, *floor["rooms"]) for s in part["systems"] for d in s["devices"])]
            many = any(listed[i["source_code"]] > 1 for i in held)
            for room, systems in [(None, floor["systems"]), *((r["name"], r["systems"]) for r in floor["rooms"])]:
                for device in (d for s in systems for d in s["devices"]):
                    found[(device["source_code"], device["external_id"])] = (number, _client_number(floor), room, many)
    return found


def qualify(sources: Sequence[tuple[str, Sequence[TreeNode], dict[str, dict]]], *, test_sources: Collection[str],
            test_switch: bool = False, live_run_exists: bool = True) -> list[dict]:
    """Every device as {source_code, external_id, reason, device}: ``device`` holds the fields of ``sync_assets`` when ``reason`` is
    None. ``test_sources``: the sources whose run is test data. A source with no labels at all lists every node."""
    test_allowed = test_switch is True and live_run_exists is False
    places: dict = {}
    for test in (False, True):   # test data never names or shapes a live location
        places.update(_places([s for s in sources if (s[0] in test_sources) is test]))
    out = []
    for code, nodes, _ in sources:
        labelled = any(n.labels for n in nodes)
        for n in sorted(nodes, key=lambda n: n.external_id):
            labels = n.labels or {}
            if labelled and labels.get("role") != "device":
                continue
            place, device = places.get((code, n.external_id)), None
            if not labelled:
                reason = "unlabelled_source"
            elif code in test_sources and not test_allowed:
                reason = "test_data_not_allowed"
            elif n.status != STATUS_ACTIVE:
                reason = "not_listed"
            elif labels.get("category") not in SYSTEM_CODES:
                reason = "no_category"
            elif place is None:
                reason = "no_floor"
            elif not _WHOLE.fullmatch(place[1] or ""):
                reason = "floor_not_numbered"
            elif place[3]:
                reason = "building_not_numbered"
            elif not _sync_accepts(n, place[2]):
                reason = "invalid_input"
            else:
                reason = None
                device = {"external_id": n.external_id, "name": n.name, "asset_type": n.vendor_type, "category": labels["category"],
                          "building": place[0], "floor": int(place[1]), "room": place[2]}
            out.append({"source_code": code, "external_id": n.external_id, "reason": reason, "device": device})
    return out
