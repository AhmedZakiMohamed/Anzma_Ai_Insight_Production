"""Step B, stage 3 (step-b-design.md): the Discovery box keeps the connector's labels, gives unnumbered buildings and floors an Anzma
number, decides visibility from labels, merges one Core building's sources into one tree and keeps an engineer's placements. The real
box over the in-memory store (no database)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode  # noqa: E402
from app.boxes.discovery.impl import adapter  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402

NO_LABEL = {"system": None, "category": None, "safety": None, "number": None, "vendor": None}


def node(ext, role, parent=None, name=None, **labels):
    return RawNode(ext, parent, "thing", name or ext, None, 1, True, None if role is None else {"role": role, **NO_LABEL, **labels})


BMS = [node("b", "building", name="Tower", number="12"), node("f3", "floor", "b", "Level 3", number="3"),
       node("srv", "room", "f3", "Server Room"), node("stat", "device", "srv", "T-301", system="BMS", safety=False, vendor="Acme"),
       node("smoke", "device", "srv", "SD-301", system="Fire alarm", safety=True), node("ahu", "device", "f3", "AHU-3", system="BMS"),
       node("spare", "device", None, "Spare meter", system="BMS"), node("misc", "other", "b", "Trend logs")]
ACCESS = [node("b", "building", name="Tower HQ", number="12"), node("f3", "floor", "b", "3rd floor", number="3"),
          node("srv", "room", "f3", " server room "), node("reader", "device", "srv", "Reader", system="Access control", safety=True)]


@pytest.fixture
def store(monkeypatch):
    return MemoryStore(sources={"ACC": 2, "BMS": 1, "OLD": 3}).apply(monkeypatch)


@pytest.fixture
def box(store):
    return api.discovery_box(FakeDb())


def run(box, source="BMS", nodes=BMS):
    return box.run_discovery_from_nodes(source, nodes)


def site(box, *sources):
    return box.site_tree(sources or ("BMS", "ACC"))


def ids(items):
    return sorted((i["source_code"], i["external_id"]) for i in items)


def needs(tree):
    return {(i["source_code"], i["external_id"]): i["reason"] for i in tree["needs_placing"]}


def code(exc):
    return exc.value.status, exc.value.code


# ---- labels
def test_labels_come_from_the_inventory_rows_and_a_row_without_a_role_is_unlabelled():
    row = {"external_id": "a", "parent_external_id": None, "asset_type": "x", "name": None, "location": None, "point_count": 0, "unmapped": False}
    labelled = {**row, "external_id": "b", **NO_LABEL, "role": "device", "system": "BMS"}
    a, b = adapter.nodes_from_inventory([{**row, **NO_LABEL, "role": None}, labelled], complete=True)[0]
    assert a.labels is None and b.labels == {**NO_LABEL, "role": "device", "system": "BMS"}


def test_a_changed_label_is_a_change_and_a_missing_node_keeps_its_labels(box):
    run(box, nodes=[node("a", "device", system="BMS"), node("c", "device", system="BMS")])
    second = run(box, nodes=[node("a", "device", system="HVAC")])
    assert (second.changed_count, second.missing_count) == (1, 1)
    assert {n.external_id: n.labels["system"] for n in box.latest_tree("BMS").nodes} == {"a": "HVAC", "c": "BMS"}


@pytest.mark.parametrize("labels", [{"role": "king"}, {"role": "device", "system": "x" * 129}, {"role": "device", "safety": "yes"},
                                    {"role": "device", "extra": 1}])
def test_bad_labels_are_refused_before_anything_is_stored(box, store, labels):
    with pytest.raises(DiscoveryError) as exc:
        run(box, nodes=[RawNode("a", None, "t", None, None, 0, True, labels)])
    assert code(exc) == (422, "NODES_INVALID") and store.runs == []


# ---- visibility and health
def test_one_building_rule_needs_every_node_labelled_and_at_most_one_building_missing_ones_counted(box):
    assert box.single_building_run("BMS") is None                               # never ran
    assert run(box).run_id == box.single_building_run("BMS")
    run(box, "OLD", [node("a", None)])
    assert box.single_building_run("OLD") is None                               # unlabelled = unknown = hidden
    run(box, "ACC", [node("b1", "building"), node("b2", "building")])
    assert box.single_building_run("ACC") is None
    run(box, "ACC", [node("b1", "building")])                                   # b2 is now missing, and still counts
    assert box.single_building_run("ACC") is None


# ---- numbers
def test_unnumbered_buildings_and_floors_get_one_number_once_and_keep_it(box, store):
    nodes = [node("b", "building"), node("f", "floor", "b"), node("g", "floor", "b", number="2"), node("h", "floor", "b")]
    run(box, nodes=nodes)
    first = {k[2]: v["assigned_number"] for k, v in store.settings.items()}
    assert first == {"b": "1", "f": "3", "h": "4"}                              # next free, never one the client uses
    run(box, nodes=[*nodes, node("i", "floor", "b")])
    assert {k[2]: v["assigned_number"] for k, v in store.settings.items()} == {**first, "i": "5"}
    floors = site(box, "BMS")["buildings"][0]["floors"]
    assert [f["number"] for f in floors] == ["2", "3", "4", "5"]
    assert [f["items"][0]["number_assigned"] for f in floors] == [False, True, True, True]


# ---- the merged tree
def test_two_sources_give_one_building_one_floor_and_one_room(box):
    run(box), run(box, "ACC", ACCESS)
    tree = site(box)
    (building,), = [tree["buildings"]]
    assert building["number"] == "12" and building["names"] == ["Tower", "Tower HQ"]
    (floor,) = building["floors"]
    assert floor["number"] == "3" and floor["names"] == ["3rd floor", "Level 3"]
    (room,) = floor["rooms"]
    assert ids(room["items"]) == [("ACC", "srv"), ("BMS", "srv")]
    assert {s["name"]: ids(s["devices"]) for s in room["systems"]} == {
        "Access control": [("ACC", "reader")], "BMS": [("BMS", "stat")], "Fire alarm": [("BMS", "smoke")]}
    assert [(s["name"], ids(s["devices"])) for s in floor["systems"]] == [("BMS", [("BMS", "ahu")])]   # no room: under the floor
    assert (floor["room_count"], floor["device_count"], floor["devices_per_system"]) == (1, 4, {"Access control": 1, "BMS": 2, "Fire alarm": 1})
    assert [(s["name"], s["device_count"], s["vendors"]) for s in tree["systems"]] == [
        ("Access control", 1, []), ("BMS", 3, ["Acme"]), ("Fire alarm", 1, [])]
    assert needs(tree) == {("BMS", "spare"): "no_floor"} and ids(tree["unlabelled"]) == [("BMS", "misc")]
    smoke = next(s for s in room["systems"] if s["name"] == "Fire alarm")["devices"][0]
    assert smoke["safety"] is True and smoke["safety_confirmed"] is False and tree["test_data"] is False


def test_folders_and_unlabelled_nodes_are_listed_and_children_hang_on_the_nearest_labelled_ancestor(box):
    run(box, nodes=[node("b", "building"), node("f", "floor", "b"), node("dir", "other", "f"), node("plain", None, "dir"),
                    node("d", "device", "plain", system="BMS"), node("unnamed", "room", "f", " "), node("e", "device", "unnamed", system="BMS")])
    tree = site(box, "BMS")
    floor = tree["buildings"][0]["floors"][0]
    assert ids(floor["systems"][0]["devices"]) == [("BMS", "d"), ("BMS", "e")] and floor["rooms"] == []
    assert ids(tree["unlabelled"]) == [("BMS", "dir"), ("BMS", "plain"), ("BMS", "unnamed")] and tree["needs_placing"] == []


def test_no_floor_no_building_and_no_system_need_placing(box):
    run(box, nodes=[node("b1", "building", number="1"), node("b2", "building", number="2"), node("lost", "floor", number="9"),
                    node("x", "device", "lost", system="BMS"), node("room", "room", "b1"), node("f", "floor", "b1", number="1"),
                    node("y", "device", "f")])
    tree = site(box, "BMS")
    assert needs(tree) == {("BMS", "lost"): "no_building", ("BMS", "x"): "no_building", ("BMS", "room"): "no_floor",
                           ("BMS", "y"): "no_system"}
    assert [b["number"] for b in tree["buildings"]] == ["1", "2"]


def test_a_duplicate_client_number_inside_one_source_needs_placing(box):
    run(box, nodes=[node("b", "building"), node("f1", "floor", "b", number="3"), node("f2", "floor", "b", number="3"),
                    node("d", "device", "f1", system="BMS")])
    tree = site(box, "BMS")
    assert needs(tree) == dict.fromkeys([("BMS", "f1"), ("BMS", "f2"), ("BMS", "d")], "duplicate_number")
    assert [f for b in tree["buildings"] for f in b["floors"]] == []
    run(box, "ACC", [node("b1", "building", number="7"), node("b2", "building", number="7"), node("g", "floor", "b1", number="1")])
    assert needs(site(box, "ACC")) == dict.fromkeys([("ACC", "b1"), ("ACC", "b2"), ("ACC", "g")], "duplicate_number")


def test_a_source_without_a_building_joins_the_only_numbered_one_else_the_registered_building(box):
    run(box, "ACC", ACCESS)
    run(box, nodes=[node("f", "floor", number="3")])
    assert [(b["number"], len(b["floors"])) for b in site(box)["buildings"]] == [("12", 1)]
    run(box, "ACC", [node("b", "building"), node("g", "floor", "b", number="3")])   # one unnumbered building: the registered one
    run(box, nodes=[node("f", "floor", number="3")])
    tree = site(box)
    assert [(b["number"], [f["number"] for f in b["floors"]]) for b in tree["buildings"]] == [("1", ["3"])]   # "1" is Anzma's, shown only


def test_an_assigned_floor_number_never_matches_across_sources(box):
    run(box, "BMS", [node("f", "floor")]), run(box, "ACC", [node("g", "floor")])   # both are assigned "1"
    assert needs(site(box)) == {("BMS", "f"): "unmatched_floor", ("ACC", "g"): "unmatched_floor"}
    assert [f["number"] for f in site(box, "BMS")["buildings"][0]["floors"]] == ["1"]   # one source alone: nothing to match


def test_missing_items_are_listed_and_not_counted(box):
    run(box)
    run(box, nodes=[n for n in BMS if n.external_id != "stat"])
    tree = site(box, "BMS")
    floor = tree["buildings"][0]["floors"][0]
    stat = next(s for s in floor["rooms"][0]["systems"] if s["name"] == "BMS")["devices"][0]
    assert stat["status"] == "missing" and floor["device_count"] == 2
    assert {s["name"]: s["device_count"] for s in tree["systems"]} == {"BMS": 2, "Fire alarm": 1}


# ---- placements and safety confirmations
def place(box, ext, source="BMS", **kw):
    return box.place_item(source, ext, 7, site_sources=("ACC", "BMS"), **kw)


def test_a_placement_wins_over_the_connector_and_survives_a_second_run(box, store):
    run(box), run(box, "ACC", ACCESS)
    place(box, "spare", parent_source="ACC", parent_external_id="srv")
    run(box)
    tree = site(box)
    room = tree["buildings"][0]["floors"][0]["rooms"][0]
    assert ("BMS", "spare") in ids(next(s for s in room["systems"] if s["name"] == "BMS")["devices"]) and tree["needs_placing"] == []
    place(box, "spare", system="Fire alarm")                                     # system only: the parent stays
    room = site(box)["buildings"][0]["floors"][0]["rooms"][0]
    assert ("BMS", "spare") in ids(next(s for s in room["systems"] if s["name"] == "Fire alarm")["devices"])
    entry = store.audits[-1]
    assert entry[0] == store.runs[-1]["run_id"] and entry[1]["action"] == "item_placed" and entry[1]["actor"] == "user:7"
    assert "Spare" not in str(entry)


def test_placement_refusals(box):
    run(box), run(box, "ACC", ACCESS), run(box, "OLD", [node("o", "floor")])
    for ext, kw, expected in (("nope", {"system": "BMS"}, (404, "ITEM_NOT_FOUND")),
                              ("spare", {}, (422, "NOTHING_TO_CHANGE")),
                              ("spare", {"system": "BMS"}, None),
                              ("spare", {"parent_source": "BMS"}, (422, "PLACEMENT_INVALID")),
                              ("spare", {"parent_external_id": "b"}, (409, "PARENT_INVALID")),
                              ("spare", {"parent_external_id": "nope"}, (409, "PARENT_INVALID")),
                              ("spare", {"parent_source": "OLD", "parent_external_id": "o"}, (409, "PARENT_INVALID")),
                              ("srv", {"parent_external_id": "srv"}, (409, "PARENT_INVALID")),
                              ("srv", {"system": "BMS"}, (409, "ITEM_NOT_PLACEABLE")),
                              ("f3", {"parent_external_id": "srv"}, (409, "ITEM_NOT_PLACEABLE")),
                              ("spare", {"system": "Invented"}, (422, "SYSTEM_UNKNOWN")),
                              ("spare", {"system": "<b>\n"}, (422, "PLACEMENT_INVALID"))):
        if expected is None:
            expected, kw = (422, "NOTHING_TO_CHANGE"), {"system": "BMS"}
            place(box, ext, system="Fire alarm"), place(box, ext, **kw)
        with pytest.raises(DiscoveryError) as exc:
            place(box, ext, **kw)
        assert code(exc) == expected, (ext, kw)


def test_safety_confirmation_is_stored_once_and_only_for_a_safety_item(box, store):
    run(box)
    box.confirm_safety("BMS", "smoke", 7)
    run(box)
    room = site(box, "BMS")["buildings"][0]["floors"][0]["rooms"][0]
    assert next(s for s in room["systems"] if s["name"] == "Fire alarm")["devices"][0]["safety_confirmed"] is True
    assert any(e["action"] == "safety_confirmed" for _, e in store.audits)
    for ext, expected in (("smoke", (422, "NOTHING_TO_CHANGE")), ("stat", (422, "NOTHING_TO_CHANGE")), ("nope", (404, "ITEM_NOT_FOUND"))):
        with pytest.raises(DiscoveryError) as exc:
            box.confirm_safety("BMS", ext, 7)
        assert code(exc) == expected


def test_test_data_and_live_data_never_share_a_setting(box, store, monkeypatch):
    on = api.discovery_box(FakeDb(), accept_test_data=True)
    rows = [{"external_id": "d", "parent_external_id": None, "asset_type": "x", "name": "d", "location": None, "point_count": 0,
             "unmapped": False, **NO_LABEL, "role": "device", "safety": True}]
    monkeypatch.setattr("app.boxes.db.api.latest_snapshot", lambda cur, sid, origin: {"snapshot_pk": 1, "complete": True})
    monkeypatch.setattr("app.boxes.db.api.inventory_nodes", lambda cur, sid, pk: rows)
    on.run_discovery_from_inventory("BMS", evidence_origin="lab_restored_backup")
    on.confirm_safety("BMS", "d", 7)
    assert site(on, "BMS")["test_data"] is True
    on.run_discovery_from_inventory("BMS")
    assert site(on, "BMS")["needs_placing"][0]["safety_confirmed"] is False and site(on, "BMS")["test_data"] is False
    assert [k[1] for k in store.settings] == [True]


# ---- what a caller of one building may learn and use (review findings)
def test_the_reply_says_nothing_about_a_parent_in_a_source_the_caller_cannot_see(box):
    run(box), run(box, "ACC", ACCESS)
    place(box, "spare", parent_source="ACC", parent_external_id="srv")
    reply = box.place_item("BMS", "spare", 7, site_sources=("BMS",), system="Fire alarm")
    assert reply == {"source": "BMS", "external_id": "spare", "parent_source": None, "parent_external_id": None, "system": "Fire alarm"}
    assert place(box, "spare", system="BMS")["parent_source"] == "ACC"      # visible again: shown


def test_writes_recheck_the_confirmed_runs_under_the_lock(box, store):
    first, acc = run(box).run_id, run(box, "ACC", ACCESS).run_id
    now = {"BMS": run(box).run_id, "ACC": acc}                                  # a run landed after the route's check of BMS
    stale_acc = {"BMS": now["BMS"], "ACC": first}
    for call in (lambda: place(box, "spare", system="Fire alarm", confirmed={**now, "BMS": first}),
                 lambda: place(box, "spare", parent_source="ACC", parent_external_id="srv", confirmed=stale_acc),
                 lambda: place(box, "spare", system="Access control", confirmed=stale_acc),
                 lambda: place(box, "spare", system="Fire alarm", confirmed={"BMS": now["BMS"]}),   # ACC was never confirmed
                 lambda: box.confirm_safety("BMS", "smoke", 7, confirmed={"BMS": first})):
        with pytest.raises(DiscoveryError) as exc:
            call()
        assert code(exc) == (404, "SOURCE_NOT_FOUND")
    assert not any("placed_by" in v or "safety_confirmed_by" in v for v in store.settings.values())
    place(box, "spare", system="Access control", confirmed=now)
    box.confirm_safety("BMS", "smoke", 7, confirmed=now)


def test_a_parent_or_system_must_come_from_the_same_kind_of_data_as_the_item(store, monkeypatch):
    on = api.discovery_box(FakeDb(), accept_test_data=True)
    on.run_discovery_from_nodes("BMS", BMS)                                     # live
    rows = [{"external_id": e, "parent_external_id": p, "asset_type": "x", "name": e, "location": None, "point_count": 0, "unmapped": False,
             **NO_LABEL, "role": r, "system": s} for e, p, r, s in (("f", None, "floor", None), ("d", "f", "device", "Test system"))]
    monkeypatch.setattr("app.boxes.db.api.latest_snapshot", lambda cur, sid, origin: {"snapshot_pk": 1, "complete": True})
    monkeypatch.setattr("app.boxes.db.api.inventory_nodes", lambda cur, sid, pk: rows)
    on.run_discovery_from_inventory("ACC", evidence_origin="lab_restored_backup")
    for kw, expected in (({"parent_source": "ACC", "parent_external_id": "f"}, (409, "PARENT_INVALID")),
                         ({"system": "Test system"}, (422, "SYSTEM_UNKNOWN"))):
        with pytest.raises(DiscoveryError) as exc:
            place(on, "spare", **kw)
        assert code(exc) == expected


# ---- bounds
def test_a_building_with_too_many_items_is_refused_before_any_node_is_read(box, monkeypatch):
    from app.boxes.db import api as db_api
    from app.boxes.discovery.impl import box as impl
    run(box)
    run(box, nodes=BMS[:-1])                                                    # 7 listed + 1 missing
    run(box, "ACC", ACCESS)                                                     # 4
    monkeypatch.setattr(impl, "MAX_NODES", 12)
    assert site(box)["buildings"]
    monkeypatch.setattr(impl, "MAX_NODES", 11)
    monkeypatch.setattr(db_api, "discovery_tree_nodes", lambda *a: pytest.fail("no node may be read"))
    with pytest.raises(DiscoveryError) as exc:
        site(box)
    assert code(exc) == (422, "SITE_TOO_LARGE")


def test_a_system_name_is_checked_without_building_the_site_tree(box, monkeypatch):
    from app.boxes.discovery.impl import site as pure
    run(box), run(box, "ACC", ACCESS)
    monkeypatch.setattr(pure, "build_site", lambda *a: pytest.fail("the whole tree must not be built"))
    place(box, "spare", system="Access control")
    with pytest.raises(DiscoveryError) as exc:
        place(box, "spare", system="Invented")
    assert code(exc) == (422, "SYSTEM_UNKNOWN")


# ---- audit findings
def test_a_replaced_building_does_not_break_the_merge(box):
    run(box, nodes=[node("b1", "building", number="1"), node("f", "floor", "b1", number="3")])
    run(box, "ACC", [node("f", "floor", number="3")])
    run(box, nodes=[node("b2", "building", number="2"), node("f", "floor", "b2", number="3")])   # b1 is now missing
    tree = site(box)
    two = next(b for b in tree["buildings"] if b["number"] == "2")
    assert [ids(f["items"]) for f in two["floors"]] == [[("ACC", "f"), ("BMS", "f")]] and tree["needs_placing"] == []
    run(box, nodes=[])                                                                           # none active: the missing ones count again
    assert [b["number"] for b in site(box, "BMS")["buildings"]] == ["1", "2"]


def test_a_source_that_stops_listing_its_building_uses_the_registered_one(box):
    nodes = [node("b", "building", number="1"), node("f", "floor", "b", number="3")]
    run(box, nodes=nodes), run(box, "ACC", nodes)
    run(box, nodes=[node("f", "floor", number="3")])                              # BMS keeps the floor, drops its building
    tree = site(box)
    assert tree["needs_placing"] == []
    (floor,) = tree["buildings"][0]["floors"]
    assert ids(floor["items"]) == [("ACC", "f"), ("BMS", "f")]


def test_a_stored_placement_under_the_other_kind_of_data_is_ignored_on_read(store, monkeypatch):
    on = api.discovery_box(FakeDb(), accept_test_data=True)
    on.run_discovery_from_nodes("BMS", [node("spare", "device", system="X")])
    on.run_discovery_from_nodes("ACC", [node("f", "floor", number="1")])
    place(on, "spare", parent_source="ACC", parent_external_id="f")                              # both live
    rows = [{"external_id": "f", "parent_external_id": None, "asset_type": "x", "name": "TEST FLOOR", "location": None, "point_count": 0,
             "unmapped": False, **NO_LABEL, "role": "floor", "number": "99"}]
    monkeypatch.setattr("app.boxes.db.api.latest_snapshot", lambda cur, sid, origin: {"snapshot_pk": 1, "complete": True})
    monkeypatch.setattr("app.boxes.db.api.inventory_nodes", lambda cur, sid, pk: rows)
    on.run_discovery_from_inventory("ACC", evidence_origin="lab_restored_backup")
    tree = site(on)
    assert needs(tree) == {("BMS", "spare"): "no_floor"} and tree["buildings"][0]["floors"][0]["device_count"] == 0


def test_an_assigned_building_number_is_shown_and_never_matched(box):
    run(box, nodes=[node("b", "building"), node("f", "floor", "b", number="3")])
    (building,) = site(box, "BMS")["buildings"]
    assert building["number"] == "1" and building["items"][0]["number_assigned"] is True
    run(box, "ACC", [node("b", "building", number="1"), node("g", "floor", "b", number="3")])     # a client "1" stays its own match key
    (merged,) = site(box)["buildings"]
    assert merged["number"] == "1" and len(merged["floors"]) == 1


@pytest.mark.parametrize("nodes,item,parent", [
    ([node("f", "floor", number="1"), node("a", "device", "f", system="H"), node("r", "room", "a")], "a", "r"),
    ([node("f", "floor", number="1"), node("a", "device", "f", system="H"), node("d", "device", "a", system="H"), node("r", "room", "d")], "a", "r")])
def test_a_parent_that_sits_under_the_item_is_refused(box, store, nodes, item, parent):
    run(box, nodes=nodes)
    with pytest.raises(DiscoveryError) as exc:
        box.place_item("BMS", item, 7, site_sources=("BMS",), parent_external_id=parent)
    assert code(exc) == (409, "PARENT_INVALID") and not any("placed_by" in v for v in store.settings.values())


def test_a_loop_through_an_earlier_placement_in_another_source_is_refused(box):
    run(box, nodes=[node("f", "floor", number="3"), node("a", "device", "f", system="H"), node("r", "room", "a")])
    run(box, "ACC", [node("f", "floor", number="3"), node("x", "device", "f", system="H"), node("r", "room", "x")])
    place(box, "x", "ACC", parent_source="BMS", parent_external_id="r")          # x sits under a's room
    with pytest.raises(DiscoveryError) as exc:
        place(box, "a", parent_source="ACC", parent_external_id="r")
    assert code(exc) == (409, "PARENT_INVALID")


def test_a_connector_flagged_safety_item_gets_an_audit_line_at_discovery(box, store):
    run(box)
    lines = [e for _, e in store.audits if "(safety item)" in e["message"]]
    assert [(e["actor"], e["action"], e["counts"]) for e in lines] == [("discovery", "safety_flagged", {"safety": 1})]
    store.audits.clear()
    run(box, nodes=[node("a", "device", system="BMS", safety=False)])            # the flagged one is now missing: nothing new to record
    assert not [e for _, e in store.audits if "(safety item)" in e["message"]]


def test_a_replaced_unnumbered_building_keeps_showing_its_anzma_number(box):
    run(box, nodes=[node("b", "building")])
    run(box, nodes=[node("b2", "building")])                                    # b is now missing
    assert site(box, "BMS")["buildings"][0]["number"] == "2"


def test_the_safety_audit_line_counts_only_items_no_person_confirmed(box, store):
    flagged = lambda: [a["counts"]["safety"] for _, a in store.audits if a["action"] == "safety_flagged"]
    two = [node("x", "device", safety=True), node("y", "device", safety=True)]
    run(box, nodes=two)
    box.confirm_safety("BMS", "x", 7)
    run(box, nodes=two)
    box.confirm_safety("BMS", "y", 7)
    run(box, nodes=two)
    assert flagged() == [2, 1]                                                  # no line once every item is confirmed
