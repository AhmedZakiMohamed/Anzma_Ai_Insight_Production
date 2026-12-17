"""Discovery engine (pure code, no database): tree, cycles, orphans, run diff, gaps, audit record."""
import logging

import pytest

from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.impl import engine
from app.boxes.discovery.types import MAX_NODES, RawNode


def node(ext, parent=None, *, vtype="folder", name=None, path=None, points=1, complete=True):
    return RawNode(ext, parent, vtype, name or f"name-{ext}", path or f"/{ext}", points, complete)


def by_id(tree):
    return {n.external_id: n for n in tree}


def test_tree_links_children_and_classifies_nothing():
    tree = by_id(engine.build_tree([node("a"), node("b", "a"), node("c", "b")]))
    assert tree["a"].parent_external_id is None
    assert tree["b"].parent_external_id == "a" and tree["c"].parent_external_id == "b"
    assert {n.kind for n in tree.values()} == {"unclassified"} and {n.status for n in tree.values()} == {"active"}
    assert all(n.gap_reasons == () for n in tree.values())


def test_orphan_becomes_a_root_with_a_gap_and_is_not_dropped():
    tree = by_id(engine.build_tree([node("a"), node("x", "gone")]))
    assert tree["x"].parent_external_id is None and tree["x"].gap_reasons == ("orphan_parent_missing",)


def test_a_cycle_is_cut_once_deterministically_and_flagged():
    tree = by_id(engine.build_tree([node("b", "c"), node("c", "a"), node("a", "b"), node("z", "a")]))
    assert tree["a"].parent_external_id is None and tree["a"].gap_reasons == ("parent_cycle",)   # smallest id is cut
    assert tree["b"].parent_external_id == "c" and tree["c"].parent_external_id == "a" and tree["z"].parent_external_id == "a"
    assert tree["b"].gap_reasons == ()


def test_self_parent_is_a_cycle():
    tree = by_id(engine.build_tree([node("a", "a")]))
    assert tree["a"].parent_external_id is None and tree["a"].gap_reasons == ("parent_cycle",)


def test_a_very_deep_chain_does_not_recurse():
    nodes = [node("n0")] + [node(f"n{i}", f"n{i - 1}") for i in range(1, 5000)]
    assert len(engine.build_tree(nodes)) == 5000


def test_every_gap_reason_is_stored_per_node():
    nodes = [node("ok"), node("empty", points=0), node("part", complete=False), node("part0", points=0, complete=False),
             node("orph", "gone", points=0), node("unm"), node("cyc", "cyc", points=0)]
    tree = by_id(engine.build_tree(nodes, unmapped_points={"unm": 3, "ok": 0}))
    assert tree["ok"].gap_reasons == ()                       # unmapped count 0 is no gap
    assert tree["empty"].gap_reasons == ("no_data",)
    assert tree["part"].gap_reasons == ("discovery_incomplete",)
    assert tree["part0"].gap_reasons == ("discovery_incomplete",)  # an incomplete listing never claims "no data"
    assert tree["orph"].gap_reasons == ("orphan_parent_missing", "no_data")   # both kept, in GAP_REASONS order
    assert tree["unm"].gap_reasons == ("unmapped_points",)
    assert tree["cyc"].gap_reasons == ("parent_cycle", "no_data")
    assert [(g.external_id, g.reason) for g in engine.gap_list(list(tree.values()))] == [
        ("cyc", "parent_cycle"), ("cyc", "no_data"), ("empty", "no_data"), ("orph", "orphan_parent_missing"), ("orph", "no_data"),
        ("part", "discovery_incomplete"), ("part0", "discovery_incomplete"), ("unm", "unmapped_points")]


def test_several_reasons_at_once_including_unmapped():
    tree = engine.build_tree([node("x", "gone", points=2, complete=False)], unmapped_points={"x": 2})
    assert tree[0].gap_reasons == ("orphan_parent_missing", "discovery_incomplete", "unmapped_points")


def test_unmapped_points_is_not_reported_without_mapping_info():
    assert engine.build_tree([node("a")])[0].gap_reasons == ()


def test_diff_new_changed_missing():
    before = [node("keep"), node("move", "keep"), node("rename"), node("gone")]
    after = [node("keep"), node("move", "other"), node("rename", name="other-name"), node("other"), node("fresh")]
    diff = engine.diff_nodes(before, after)
    assert diff.new == ("fresh", "other") and diff.changed == ("move", "rename") and diff.missing == ("gone",)
    same = engine.diff_nodes(after, after)
    assert (same.new, same.changed, same.missing) == ((), (), ())


def test_a_node_listed_again_after_missing_is_returned_not_new():
    diff = engine.diff_nodes([node("a")], [node("a"), node("back"), node("fresh")], previously_missing={"back", "still"})
    assert diff.returned == ("back",) and diff.new == ("fresh",) and diff.missing == () and diff.changed == ()
    assert engine.diff_nodes([], [], {"still"}).returned == ()     # still absent: not returned and not "went missing" again


def test_a_changed_point_count_is_a_change():
    assert engine.diff_nodes([node("a", points=1)], [node("a", points=2)]).changed == ("a",)


def test_missing_nodes_are_kept_and_marked_never_deleted():
    first = engine.build_tree([node("a"), node("b", "a"), node("c", "a", points=0)])
    second = engine.build_tree([node("a")])
    merged = by_id(engine.carry_missing(second, first))
    assert set(merged) == {"a", "b", "c"}
    assert merged["a"].status == "active" and merged["b"].status == "missing" and merged["c"].status == "missing"
    assert merged["b"].parent_external_id == "a" and merged["b"].name == "name-b"
    # a node that stays missing stays kept; one that returns is active again
    third = by_id(engine.carry_missing(engine.build_tree([node("a")]), list(merged.values())))
    assert third["b"].status == "missing"
    back = by_id(engine.carry_missing(engine.build_tree([node("a"), node("b", "a")]), list(merged.values())))
    assert back["b"].status == "active" and back["c"].status == "missing"


def test_missing_nodes_are_not_listed_as_gaps():
    merged = engine.carry_missing(engine.build_tree([node("a")]), engine.build_tree([node("a"), node("b", points=0)]))
    assert engine.gap_list(merged) == []


def test_validation_refuses_bad_input_without_echoing_it():
    for bad in ([node("a"), node("a")], [node("")], [node("x" * 129)], [node("a", name="n" * 3000)],
                [RawNode("a", None, "folder", "n", "/a", -1)], [RawNode("a", None, "", "n", "/a", 0)],
                ["not a node"], [node("p", "")]):
        with pytest.raises(DiscoveryError) as err:
            engine.validate_nodes(bad)
        assert err.value.code == "NODES_INVALID" and err.value.status == 422
        assert "x" * 129 not in err.value.message and "n" * 3000 not in err.value.message
    with pytest.raises(DiscoveryError) as err:
        engine.validate_nodes([node(str(i)) for i in range(MAX_NODES + 1)])
    assert err.value.code == "TOO_MANY_NODES"
    engine.validate_nodes([])   # an empty listing is valid input (everything becomes missing)


def test_audit_record_has_run_id_and_counts_but_no_ids_or_names(caplog):
    secret = [node("SECRET-ID", name="SECRET-NAME", path="/SECRET-PATH")]
    counts = engine.run_counts(engine.build_tree(secret), engine.diff_nodes([], secret), complete=True)
    entry = engine.audit_entry(7, counts)
    assert entry["message"] == "auto-approved by discovery" and entry["actor"] == "discovery" and entry["run_id"] == 7
    assert entry["counts"] == {"nodes": 1, "new": 1, "returned": 0, "changed": 0, "missing": 0, "gaps": 0, "complete": True}
    with caplog.at_level(logging.INFO, logger="anzma.discovery"):
        engine.log_run(7, counts)
    text = str(entry) + caplog.text
    assert "SECRET" not in text and "auto-approved by discovery" in caplog.text
