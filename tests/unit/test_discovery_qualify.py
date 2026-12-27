"""Who qualifies to become a Core asset (charts stage 2): the reasons first, then the fields handed to sync_assets."""
import pytest

from app.boxes.discovery.impl.qualify import qualify
from app.boxes.discovery.types import TreeNode


def node(ext, role, parent=None, *, name=None, status="active", number=None, category="HVAC", system="BMS", labelled=True):
    labels = {"role": role, "system": system, "category": category if role == "device" else None, "safety": None,
              "number": number, "vendor": None} if labelled else None
    return TreeNode(ext, parent, "unclassified", 0.0, status, (), f"type-{role}", name or ext, None, 1, labels)


def tree(*devices, floor="3"):
    return [node("b", "building", number="12"), node("f", "floor", "b", number=floor), node("r", "room", "f", name="Plant"), *devices]


def reasons(rows):
    return {(r["source_code"], r["external_id"]): r["reason"] for r in rows}


def one(nodes, settings=None, **kw):
    (row,) = qualify([("s", nodes, settings or {})], **{"test_sources": (), **kw})
    return row


def test_not_currently_listed():
    assert one(tree(node("d", "device", "f", status="missing")))["reason"] == "not_listed"


def test_no_category_or_one_that_is_not_a_system_code():
    for category in (None, "BMS", "hvac"):
        assert one(tree(node("d", "device", "f", category=category)))["reason"] == "no_category"


def test_no_floor():
    assert one(tree(node("d", "device")))["reason"] == "no_floor"


def test_floor_without_a_whole_client_number():
    for number in ("G", "B1", "1.5", "", "12345", "-1"):
        assert one(tree(node("d", "device", "f"), floor=number))["reason"] == "floor_not_numbered", number


def test_an_anzma_assigned_number_does_not_count():
    assert one(tree(node("d", "device", "f"), floor=None), {"f": {"assigned_number": "1"}})["reason"] == "floor_not_numbered"


def test_a_duplicate_client_floor_number_is_no_floor():
    nodes = tree(node("d", "device", "f"), node("f2", "floor", "b", number="3"))
    assert one(nodes)["reason"] == "no_floor"


def test_unlabelled_source_lists_every_node():
    rows = qualify([("s", [node("a", "device", labelled=False), node("b", "device", labelled=False)], {})], test_sources=())
    assert reasons(rows) == {("s", "a"): "unlabelled_source", ("s", "b"): "unlabelled_source"} and not any(r["device"] for r in rows)


def test_test_data_needs_the_switch_and_no_live_run():
    sources = [("s", tree(node("d", "device", "f")), {})]
    for switch, live in ((False, False), (False, True), (True, True)):
        (row,) = qualify(sources, test_sources={"s"}, test_switch=switch, live_run_exists=live)
        assert row["reason"] == "test_data_not_allowed" and row["device"] is None
    (row,) = qualify(sources, test_sources={"s"}, test_switch=True, live_run_exists=False)
    assert row["reason"] is None


def test_test_data_never_shapes_a_live_location():
    live = ("live", [node("d", "device", "f"), node("f", "floor", number="3")], {})
    test = ("test", [node("b", "building", number="99")], {})
    rows = qualify([live, test], test_sources={"test"})
    assert rows[0]["device"]["building"] is None


def test_test_data_is_refused_when_live_run_exists_is_left_out():
    (row,) = qualify([("s", tree(node("d", "device", "f")), {})], test_sources={"s"}, test_switch=True)
    assert row["reason"] == "test_data_not_allowed"


def test_test_sources_has_no_default():
    with pytest.raises(TypeError):
        qualify([])


def test_with_two_buildings_an_unnumbered_one_is_not_linked():
    nodes = [*tree(node("d", "device", "f")), node("b2", "building"), node("g", "floor", "b2", number="3"), node("e", "device", "g")]
    assert reasons(qualify([("s", nodes, {})], test_sources=())) == {("s", "d"): "building_not_numbered", ("s", "e"): "building_not_numbered"}


def test_a_source_of_two_numbered_buildings_links_nothing():
    nodes = [*tree(node("d", "device", "f")), node("b2", "building", number="13"), node("g", "floor", "b2", number="3"), node("e", "device", "g")]
    assert reasons(qualify([("s", nodes, {})], test_sources=())) == {("s", "d"): "building_not_numbered", ("s", "e"): "building_not_numbered"}


def test_a_missing_second_building_does_not_let_the_other_borrow_a_number():
    many = [node("x", "building"), node("y", "building", status="missing"), node("f", "floor", "x", number="4"), node("e", "device", "f")]
    rows = qualify([("a", [node("b", "building", number="12")], {}), ("b", many, {})], test_sources=())
    assert reasons(rows) == {("b", "e"): "building_not_numbered"}


@pytest.mark.parametrize("held", ["floor", "room", "room_of_the_floor", "device"])
def test_a_floor_or_room_holding_items_of_a_many_building_source_is_refused(held):
    one_building = [*tree(node("on_floor", "device", "f"), node("in_room", "device", "r"))]
    towers = [node("x", "building", number="12"), node("y", "building", number="13")]
    placed = {}
    if held == "floor":
        towers.append(node("f3", "floor", "x", number="3"))
    elif held == "device":
        towers.append(node("e", "device"))
        placed = {"e": {"parent_source": "a", "parent_external_id": "f"}}
    else:
        towers.append(node("r2", "room", name="Plant" if held == "room" else "Other"))
        placed = {"r2": {"parent_source": "a", "parent_external_id": "f"}}
    rows = qualify([("a", one_building, {}), ("b", towers, placed)], test_sources=())
    assert {k: v for k, v in reasons(rows).items() if k[0] == "a"} == {("a", "on_floor"): "building_not_numbered",
                                                                      ("a", "in_room"): "building_not_numbered"}


def test_another_floor_of_the_same_building_is_still_linked():
    towers = [node("x", "building", number="12"), node("y", "building", number="13"), node("f9", "floor", "x", number="9")]
    rows = qualify([("a", tree(node("d", "device", "f")), {}), ("b", towers, {})], test_sources=())
    assert reasons(rows) == {("a", "d"): None}


def test_placed_on_a_floor_of_another_sources_unnumbered_buildings():
    towers = [node("x", "building"), node("fx", "floor", "x", number="3"), node("y", "building"), node("fy", "floor", "y", number="3")]
    placed = {d: {"parent_source": "b", "parent_external_id": f} for d, f in (("d1", "fx"), ("d2", "fy"))}
    rows = qualify([("a", [node("d1", "device"), node("d2", "device")], placed), ("b", towers, {})], test_sources=())
    assert reasons(rows) == {("a", "d1"): "building_not_numbered", ("a", "d2"): "building_not_numbered"}


def test_a_replaced_building_still_counts():
    nodes = [node("old", "building", status="missing"), node("b", "building"), node("f", "floor", "b", number="3"), node("d", "device", "f")]
    assert one(nodes)["reason"] == "building_not_numbered"


@pytest.mark.parametrize("over", [{"name": "a\tb"}, {"ext": "a\nb"}, {"room": "x" * 129}, {"room": "a\u202eb"}])
def test_text_that_sync_assets_would_refuse(over):
    nodes = [node("b", "building", number="12"), node("f", "floor", "b", number="3"), node("r", "room", "f", name=over.get("room", "Plant")),
             node(over.get("ext", "d"), "device", "r", name=over.get("name"))]
    assert one(nodes)["reason"] == "invalid_input"


def test_a_room_of_128_characters_qualifies():
    nodes = [node("f", "floor", number="3"), node("r", "room", "f", name="x" * 128), node("d", "device", "r")]
    assert one(nodes)["device"]["room"] == "x" * 128


# ---------------------------------------------------------------- qualifying
def test_fields_for_sync_assets():
    assert one(tree(node("d", "device", "r", name="AHU 3"))) == {"source_code": "s", "external_id": "d", "reason": None, "device": {
        "external_id": "d", "name": "AHU 3", "asset_type": "type-device", "category": "HVAC", "building": "12", "floor": 3, "room": "Plant"}}


def test_no_system_is_not_needed_and_safety_devices_qualify():
    device = node("d", "device", "f", system=None, category="FIRE_ALARM")
    device.labels["safety"] = True
    row = one(tree(device))
    assert row["reason"] is None and (row["device"]["floor"], row["device"]["room"]) == (3, None)


def test_an_engineer_placement_is_honoured():
    row = one(tree(node("d", "device")), {"d": {"parent_source": "s", "parent_external_id": "r"}})
    assert (row["reason"], row["device"]["floor"], row["device"]["room"]) == (None, 3, "Plant")


def test_an_unnumbered_building_is_left_out_of_the_name():
    nodes = [node("b", "building"), node("f", "floor", "b", number="4"), node("d", "device", "f")]
    row = one(nodes, {"b": {"assigned_number": "1"}})
    assert (row["device"]["building"], row["device"]["floor"]) == (None, 4)


def test_two_sources_are_two_entries():
    nodes = tree(node("d", "device", "f"))
    rows = qualify([("a", nodes, {}), ("b", nodes, {})], test_sources=())
    assert reasons(rows) == {("a", "d"): None, ("b", "d"): None}
