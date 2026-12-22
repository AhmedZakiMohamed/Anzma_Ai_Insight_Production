"""Discovery classification rules (pure, no database): one test per rule, the 0.85 boundary, every safety pattern, multi-building,
matching proposals, determinism, and no demo data."""
import pytest

from app.boxes.discovery.impl import classify, matching
from app.boxes.discovery.types import RawNode


def node(ext="n1", vtype="object", name=None, parent=None, path=None, points=0):
    return RawNode(ext, parent, vtype, name, path, points)


def one(n, children=False):
    return classify.classify_node(n, children)


@pytest.mark.parametrize("n,children,kind,rule", [
    (node(vtype="building"), True, "building", "building.type"),
    (node(vtype="floor"), True, "floor", "floor.type"),
    (node(vtype="room"), True, "zone", "zone.type"),
    (node(vtype="AHU"), True, "equipment", "equipment.type"),
    (node(vtype="analog-input"), False, "point", "point.type"),
    (node(vtype="folder"), True, "folder", "folder.type"),
    (node(vtype="server"), True, "source", "source.type"),
    (node(name="Level 3 West"), True, "floor", "floor.name"),
    (node(name="L1"), True, "floor", "floor.token"),
    (node(name="Main Building"), True, "building", "building.name"),
    (node(name="AHU_01"), True, "equipment", "equipment.name"),
    (node(name="Lobby"), True, "zone", "zone.name"),
    (node(name="Supply Air Temp"), False, "point", "point.name"),
])
def test_each_rule_gives_its_kind(n, children, kind, rule):
    got_kind, confidence, reason = one(n, children)
    assert got_kind == kind and reason.startswith(rule) and 0 < confidence <= 0.95


def test_source_rule_only_applies_to_a_root():
    assert one(node(vtype="server", parent="r"), True)[0] != "source"


def test_leaf_point_name_rule_only_applies_to_a_leaf():
    assert one(node(name="Supply Air Temp"), True)[0] == "folder"


def test_structure_fallback_and_unknown():
    assert one(node(name="Zzz"), True)[0:2] == ("folder", 0.6)
    assert one(node(name="Zzz"), False)[0:2] == ("unknown", 0.0)
    assert classify.state_for(0.0, False) == classify.REVIEW


def test_confidence_boundary_is_exactly_085():
    assert classify.state_for(0.85, False) == classify.AUTO
    assert classify.state_for(0.84, False) == classify.REVIEW
    assert classify.state_for(0.849, False) == classify.REVIEW


SAFETY_SAMPLES = ["Fire Alarm Panel", "Smoke Detector 3", "Sprinkler Zone", "Emergency Generator", "Life-Safety Gateway",
                  "lifesafety bus", "Main Door Controller", "Access Control Unit", "Emergency UPS"]


@pytest.mark.parametrize("text", SAFETY_SAMPLES)
def test_every_safety_pattern_is_auto_approved_at_high_confidence_and_keeps_the_flag(text):
    assert classify.is_safety(node(name=text))
    assert classify.state_for(1.0, True) == classify.AUTO   # owner decision 2026-12-21: one rule, state_for
    rows, _ = classify.classify_nodes([node("a", "building", text)], [])   # building.type = 0.95
    assert rows[0]["safety"] and rows[0]["state"] == classify.AUTO


def test_a_low_confidence_safety_item_still_needs_review():
    assert classify.state_for(0.84, True) == classify.REVIEW and classify.state_for(0.85, True) == classify.AUTO
    rows, _ = classify.classify_nodes([node("a", "object", "Fire Lobby")], [])   # zone.name 0.80
    assert rows[0]["safety"] and rows[0]["state"] == classify.REVIEW


def test_safety_comes_from_the_path_too_and_plain_nodes_are_not_safety():
    assert classify.is_safety(node(name="Panel 2", path="/Site/Fire Alarm/Panel 2"))
    assert not classify.is_safety(node(name="AHU 1", path="/Site/HVAC/AHU 1"))
    rows, _ = classify.classify_nodes([node("a", "AHU", "AHU 1", path="/Site/HVAC")], [])
    assert rows[0]["state"] == classify.AUTO


def test_several_building_nodes_need_review_and_one_does_not():
    two, multi = classify.classify_nodes([node("a", "building"), node("b", "building"), node("c", "floor", parent="a")], [])
    assert multi and [r["state"] for r in two] == [classify.REVIEW, classify.REVIEW, classify.AUTO]
    assert classify.MULTI_BUILDING in two[0]["reason"]
    one_building, multi = classify.classify_nodes([node("a", "building"), node("c", "floor", parent="a")], [])
    assert not multi and {r["state"] for r in one_building} == {classify.AUTO}


def test_metric_suggestions_come_from_words_and_only_for_points_and_equipment():
    rows, _ = classify.classify_nodes([node("a", "analog-input", "Room Temp"), node("b", "analog-input", "Meter kW"),
                                       node("c", "analog-input", "Valve position"), node("d", "folder", "Temperature"),
                                       node("e", "folder", "Zzz", parent="d")], [])
    assert {r["external_id"]: r["metric_suggestions"] for r in rows} == {"a": ["temperature"], "b": ["power_kw"], "c": [], "d": [], "e": []}


ASSETS = [{"asset_id": 1, "asset_code": "AHU-01", "name": "Air Handler 1"}, {"asset_id": 2, "asset_code": "CH-1", "name": "Chiller 1"},
          {"asset_id": 3, "asset_code": "CH-2", "name": "Chiller 2"}]


def test_matching_exact_similar_and_none():
    idx = matching.index_assets(ASSETS)
    assert matching.candidates("ahu_01", idx) == [{"asset_id": 1, "score": 1.0}]
    assert matching.candidates("Chiller 1", idx)[0] == {"asset_id": 2, "score": 1.0}
    assert matching.candidates("Boiler 9", idx) == [] and matching.candidates(None, idx) == [] and matching.candidates("---", idx) == []


def test_equipment_with_two_equally_good_assets_needs_review():
    twins = ASSETS + [{"asset_id": 4, "asset_code": "X", "name": "AHU 01"}]
    rows, _ = classify.classify_nodes([node("a", "AHU", "AHU 01")], twins)
    assert len(rows[0]["asset_candidates"]) == 2 and rows[0]["state"] == classify.REVIEW and "not exact or not unique" in rows[0]["reason"]
    rows, _ = classify.classify_nodes([node("a", "AHU", "AHU 01")], ASSETS)
    assert rows[0]["state"] == classify.AUTO and rows[0]["asset_candidates"][0]["asset_id"] == 1


def test_classification_is_deterministic_and_drops_no_node():
    nodes = [node("b", "AHU", "AHU 1", parent="a"), node("a", "building", "HQ"), node("c", name="Zzz", parent="a")]
    first, second = classify.classify_nodes(nodes, ASSETS), classify.classify_nodes(list(reversed(nodes)), ASSETS)
    assert first == second and [r["external_id"] for r in first[0]] == ["a", "b", "c"]


def test_no_demo_data_and_no_model_or_network_import():
    import re
    from pathlib import Path
    src = "\n".join(Path(classify.__file__).with_name(f).read_text() for f in ("classify.py", "matching.py", "review.py"))
    assert not re.search(r"^\s*(?:from|import)\s+(?:requests|urllib|http|socket|openai|anthropic|sklearn|numpy)\b", src, re.M)
    assert not re.search(r"(?i)demo|sample site|fixture", src)


@pytest.mark.parametrize("text", ["FireAlarmPanel", "EmergencyPower", "EMERGENCYPOWER", "SmokeDetector", "DoorStatus", "Door01", "Smoke3",
                                  "Egress Stair", "EvacHorn", "Sprinkler_Valve", "LifeSafety1"])
def test_safety_matches_substrings_without_word_boundaries(text):
    assert classify.is_safety(node(name=text))


def test_a_supply_air_temp_control_is_not_safety():
    assert not classify.is_safety(node(name="Supply Air Temp", vtype="analog-input", path="/Site/HVAC/AHU 1"))


def test_safety_is_inherited_from_ancestors_even_without_a_path_and_survives_a_cycle():
    rows, _ = classify.classify_nodes([node("f", "folder", "Fire Alarm"), node("p", "folder", "Panel A", parent="f"),
                                       node("s", "analog-input", "Status", parent="p"), node("t", "analog-input", "Supply Air Temp", parent="x")], [])
    got = {r["external_id"]: (r["safety"], r["state"]) for r in rows}
    assert got == {"f": (True, "auto_approved"), "p": (True, "auto_approved"), "s": (True, "auto_approved"), "t": (False, "auto_approved")}
    loop, _ = classify.classify_nodes([node("a", "folder", "X", parent="b"), node("b", "folder", "Y", parent="a")], [])   # no hang
    assert not any(r["safety"] for r in loop)


def test_bare_l1_does_not_auto_approve_but_a_floor_type_does():
    assert classify.state_for(one(node(name="L1"), True)[1], False) == classify.REVIEW
    assert classify.state_for(one(node(vtype="floor", name="L1"), True)[1], False) == classify.AUTO


def test_a_fuzzy_asset_match_needs_review_and_an_exact_one_does_not():
    rows, _ = classify.classify_nodes([node("a", "AHU", "Air Handler")], [{"asset_id": 7, "asset_code": "X-7", "name": "Air Handlers"}])
    assert rows[0]["asset_candidates"][0]["score"] < 1.0 and rows[0]["state"] == classify.REVIEW
    rows, _ = classify.classify_nodes([node("a", "AHU", "AHU 7")], [{"asset_id": 7, "asset_code": "AHU-7", "name": "AHU 7"}])
    assert rows[0]["state"] == classify.AUTO
    rows, _ = classify.classify_nodes([node("a", "AHU", "ahu-7")], [{"asset_id": 7, "asset_code": "AHU-7", "name": "Other"}])
    assert rows[0]["state"] == classify.AUTO


@pytest.mark.parametrize("text", ["EPO Status", "FSD-3 End Switch", "Gen 1 Emerg.", "FACP", "ATS", "ats position", "Door 3", "Outdoor Door"])
def test_safety_abbreviations_and_a_real_door_named_with_outdoor(text):
    assert classify.is_safety(node(name=text))


@pytest.mark.parametrize("text", ["Outdoor Air Temp", "Indoor Humidity", "Outdoors Temp", "Stats Summary", "Repeats", "Mates"])
def test_outdoor_indoor_tokens_and_epo_ats_inside_words_are_not_safety(text):
    assert not classify.is_safety(node(name=text))


def test_name_rule_order_equipment_before_zone_point_before_zone_and_floor_token_last():
    assert one(node(name="Lobby AHU"), True)[0] == "equipment"
    assert one(node(name="Zone Temp Sensor 4"), False)[0] == "point"
    assert one(node(name="Phase L1 kW"), False)[0] == "point"
    assert one(node(name="L1"), True)[0:2] == ("floor", 0.6)
    assert one(node(vtype="folder", name="Building C"), True)[0] == "building" and one(node(vtype="folder", name="HVAC"), True)[0] == "folder"
    rows, multi = classify.classify_nodes([node("a", "folder", "Building A"), node("b", "folder", "Building B")], [])
    assert multi and {r["state"] for r in rows} == {classify.REVIEW}


def test_matching_drops_a_fuzzy_candidate_with_different_numbers():
    idx = matching.index_assets([{"asset_id": 1, "asset_code": "CH-1", "name": "Chiller 1"}, {"asset_id": 2, "asset_code": "A-9", "name": "Air Handler"}])
    assert matching.candidates("Chiller 3", idx) == []
    assert matching.candidates("Chiller 01", idx)[0]["asset_id"] == 1       # same numbers (01 = 1): still a fuzzy candidate
    assert matching.candidates("Air Handlers", idx)[0]["asset_id"] == 2      # no digits in the name: a candidate still exists
