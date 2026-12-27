"""The merged tree of one Core building (step-b-design.md): pure function, no database. Building -> Floor -> Room (only if named) ->
System -> Device, built from the connector's labels, the engineer's placements and the assigned numbers. Nothing is inferred: what
cannot be attached or matched is listed (needs_placing, unlabelled), never dropped."""
from __future__ import annotations

from collections import Counter
from typing import Any, Sequence

from app.boxes.discovery.types import STATUS_ACTIVE, STATUS_MISSING, TreeNode

_TOP = (None, None, None)   # (floor, room, building) above a node


def _number_order(group: dict) -> tuple:
    n = group["number"]
    return (n is None, not (n or "").isdecimal(), len(n or ""), n or "")


def _group(number: str | None) -> dict[str, Any]:
    return {"number": number, "items": []}


def _names(items: list[dict]) -> list[str]:
    return sorted({i["name"] for i in items if i["name"]})


def _parent(key, nodes: dict, settings: dict):
    """The parent of a node: the engineer's placement while it still points at a floor or room we see, else the connector's."""
    s = settings.get(key, {})
    placed = (s.get("parent_source"), s.get("parent_external_id"))
    if (nodes[key].labels or {}).get("role") in ("room", "device") and placed in nodes and (nodes[placed].labels or {}).get("role") in ("floor", "room"):
        return placed
    parent = (key[0], nodes[key].parent_external_id)
    return parent if parent in nodes else None


def _index(sources) -> tuple[dict, dict]:
    return ({(code, n.external_id): n for code, tree, _ in sources for n in tree},
            {(code, ext): row for code, _, rows in sources for ext, row in rows.items()})


def sits_under(sources, key, item) -> bool:
    """Whether ``item`` is ``key`` or one of its parents (connector's or placed): placing ``item`` under ``key`` would make a loop."""
    nodes, settings = _index(sources)
    seen = set()
    while key in nodes and key not in seen:
        if key == item:
            return True
        seen.add(key)
        key = _parent(key, nodes, settings)
    return False


def build_site(sources: Sequence[tuple[str, Sequence[TreeNode], dict[str, dict]]]) -> dict[str, Any]:
    """``sources``: (source_code, tree nodes, stored settings by external_id). Keys below are (source_code, external_id)."""
    nodes, settings = _index(sources)
    role = {k: (n.labels or {}).get("role") for k, n in nodes.items()}

    def client_number(key):
        return ((nodes[key].labels or {}).get("number") or "").strip() or None

    def active(key):
        return nodes[key].status == STATUS_ACTIVE

    memo: dict = {}

    def above(key):
        """(floor, nearest room, building) above a node; iterative and memoised, a loop made by placements ends at the top."""
        path, seen = [], set()
        while key not in memo and key not in seen:
            seen.add(key)
            path.append(key)
            parent = _parent(key, nodes, settings)
            if parent is None:
                break
            key = parent
        for child in reversed(path):
            parent = _parent(child, nodes, settings)
            if parent is None or parent not in memo:
                floor, room, building = _TOP
            else:
                floor, room, building = memo[parent]
            r = role.get(parent)
            if r == "building":
                floor, room, building = None, None, parent
            elif r == "floor":
                floor, room = parent, None
            elif r == "room":
                room = parent
            memo[child] = (floor, room, building)
        return memo[path[0]] if path else memo[key]

    def item(key):
        n, labels, s = nodes[key], nodes[key].labels or {}, settings.get(key, {})
        given = client_number(key)
        number = given or (s.get("assigned_number") if role[key] in ("building", "floor") else None)
        return {"source_code": key[0], "external_id": key[1], "name": n.name, "status": n.status, "number": number,
                "number_assigned": given is None and number is not None, "system": s.get("system") or labels.get("system"),
                "vendor": labels.get("vendor"), "safety": labels.get("safety"), "safety_confirmed": bool(s.get("safety_confirmed_by"))}

    keys = sorted(nodes)
    needs: list[dict] = []

    def need(key, reason):
        needs.append({**item(key), "role": role[key], "reason": reason})

    # ---- buildings: equal client number is one building; a source without one belongs to the registered building
    buildings = [k for k in keys if role[k] == "building"]
    twice = Counter((k[0], client_number(k)) for k in buildings if active(k) and client_number(k))
    bad = {k for k in buildings if client_number(k) and twice[(k[0], client_number(k))] > 1}
    registered = {}
    for code, _, _ in sources:
        mine = [k for k in buildings if k[0] == code]
        listed = [k for k in mine if active(k)]
        registered[code] = not listed or (len(listed) == 1 and client_number(listed[0]) is None)
    numbered = [k for k in buildings if k not in bad and client_number(k)]
    numbers = {client_number(k) for k in [k for k in numbered if active(k)] or numbered}   # a replaced (missing) building does not count
    default = ("n", next(iter(numbers))) if len(numbers) == 1 else ("registered",)

    def target(key):
        if client_number(key):
            return ("n", client_number(key))
        return default if registered[key[0]] else ("own", *key)

    groups: dict[tuple, dict] = {}

    def building_group(gkey):
        return groups.setdefault(gkey, {**_group(gkey[1] if gkey[0] == "n" else None), "floors": {}})

    for k in buildings:
        if k in bad:
            need(k, "duplicate_number")
        else:
            building_group(target(k))["items"].append(item(k))

    # ---- floors: equal client number within a building
    floor_home: dict = {}   # floor -> (building group key, None) or (None, reason)
    for k in (k for k in keys if role[k] == "floor"):
        b = above(k)[2]
        if b is not None:
            floor_home[k] = (None, "duplicate_number") if b in bad else (target(b), None)
        else:
            floor_home[k] = (default, None) if registered[k[0]] else (None, "no_building")
    live = [(k, g) for k, (g, _) in floor_home.items() if g is not None and active(k)]
    listing: dict = {}
    for k, g in live:
        listing.setdefault(g, set()).add(k[0])
    twice = Counter((k[0], g, client_number(k)) for k, g in live if client_number(k))
    floor_at: dict = {}   # floor -> its floor group
    for k, (g, reason) in floor_home.items():
        number = client_number(k)
        if reason is None and number and twice[(k[0], g, number)] > 1:
            reason = "duplicate_number"
        elif reason is None and not number and len(listing.get(g, ())) > 1:
            reason = "unmatched_floor"
        if reason:
            floor_home[k] = (None, reason)
            need(k, reason)
            continue
        floor = building_group(g)["floors"].setdefault(("n", number) if number else ("own", *k),
                                                       {**_group(item(k)["number"]), "rooms": {}, "systems": {}, "devices": []})
        floor["items"].append(item(k))
        floor_at[k] = floor

    # ---- rooms and devices
    unlabelled: list[dict] = []
    systems: dict[str, dict] = {}

    def room_group(floor, name):
        return floor["rooms"].setdefault(name.strip().casefold(), {"name": name.strip(), "items": [], "systems": {}})

    for k in keys:
        r = role[k]
        if r in ("building", "floor"):
            continue
        if r not in ("room", "device"):
            unlabelled.append(item(k))
            continue
        it = item(k)
        if r == "device" and it["system"] and active(k):
            found = systems.setdefault(it["system"], {"count": 0, "vendors": set()})
            found["count"] += 1
            if it["vendor"]:
                found["vendors"].add(it["vendor"])
        floor_key, room_key, _ = above(k)
        floor = floor_at.get(floor_key)
        if floor is None:
            need(k, floor_home[floor_key][1] if floor_key else "no_floor")
        elif r == "room":
            if (it["name"] or "").strip():
                room_group(floor, it["name"])["items"].append(it)
            else:
                unlabelled.append(it)   # an unnamed room is not a level of the tree
        elif not it["system"]:
            need(k, "no_system")
        else:
            room_name = (nodes[room_key].name or "").strip() if room_key else ""
            home = room_group(floor, room_name)["systems"] if room_name else floor["systems"]
            home.setdefault(it["system"], []).append(it)
            floor["devices"].append(it)

    def listed_systems(by_name):
        return [{"name": name, "devices": devices} for name, devices in sorted(by_name.items())]

    for b in groups.values():   # output only, after all matching: the one Anzma number of an unnumbered building
        given = {i["number"] for i in [i for i in b["items"] if i["status"] != STATUS_MISSING] or b["items"]}
        if b["number"] is None and len(given) == 1:
            b["number"] = given.pop()

    out = []
    for gkey, b in sorted(groups.items(), key=lambda kv: (_number_order(kv[1]), kv[0])):
        floors = []
        for _, f in sorted(b["floors"].items(), key=lambda kv: (_number_order(kv[1]), kv[0])):
            rooms = [{"name": x["name"], "items": x["items"], "systems": listed_systems(x["systems"])} for _, x in sorted(f["rooms"].items())]
            counted = [d for d in f["devices"] if d["status"] != STATUS_MISSING]
            occupied = [x for x in rooms if any(i["status"] != STATUS_MISSING for i in
                                                [*x["items"], *(d for s in x["systems"] for d in s["devices"])])]
            floors.append({"number": f["number"], "names": _names(f["items"]), "items": f["items"], "room_count": len(occupied),
                           "device_count": len(counted), "devices_per_system": dict(sorted(Counter(d["system"] for d in counted).items())),
                           "rooms": rooms, "systems": listed_systems(f["systems"])})
        out.append({"number": b["number"], "names": _names(b["items"]), "items": b["items"], "floors": floors})
    return {"buildings": out, "needs_placing": needs, "unlabelled": unlabelled,
            "systems": [{"name": name, "device_count": s["count"], "vendors": sorted(s["vendors"])} for name, s in sorted(systems.items())]}
