"""Physical and logical views of latest_tree (steps 3.7 / 3.8): fakes only, no database. No link without a rule."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode  # noqa: E402
from app.boxes.discovery.impl import engine  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402


def n(ext, parent=None):
    return RawNode(ext, parent, "folder", f"name-{ext}", f"/{ext}", 1)


# b > f > a ; z (second root) ; o (parent "ghost" is not listed: orphan) ; c1 <-> c2 (a cycle)
NODES = [n("b"), n("f", "b"), n("a", "f"), n("z"), n("o", "ghost"), n("c1", "c2"), n("c2", "c1")]


@pytest.fixture
def box(monkeypatch):
    MemoryStore().apply(monkeypatch)
    b = api.discovery_box(FakeDb())
    b.run_discovery_from_nodes("S1", NODES)
    return b


def parents(tree):
    return {x.external_id: x.parent_external_id for x in tree.nodes}


def test_physical_is_the_default_and_equals_the_stored_tree(box):
    default, physical = box.latest_tree("S1"), box.latest_tree("S1", "physical")
    assert default == physical and default.view == "physical"
    assert [x.external_id for x in default.nodes] == sorted(x.external_id for x in default.nodes) and len(default.nodes) == len(NODES)
    assert parents(default)["a"] == "f" and parents(default)["z"] is None and parents(default)["o"] is None


def test_logical_keeps_every_node_once_and_adds_only_the_derived_nodes(box):
    phys, logi = box.latest_tree("S1"), box.latest_tree("S1", "logical")
    ids = [x.external_id for x in logi.nodes]
    assert logi.view == "logical" and len(ids) == len(set(ids))
    assert set(ids) - {x.external_id for x in phys.nodes} == {"source:S1", "unlinked:S1"}
    assert {x.external_id for x in phys.nodes} <= set(ids)
    by = {x.external_id: x for x in logi.nodes}
    assert by["source:S1"].kind == "source" and by["source:S1"].parent_external_id is None and by["source:S1"].name == "S1"
    # nothing but the derived nodes' own fields differ from the physical node
    for x in phys.nodes:
        assert {**vars(by[x.external_id]), "parent_external_id": None} == {**vars(x), "parent_external_id": None}


def test_logical_links_come_only_from_a_stated_parent_or_a_derived_rule(box):
    p = parents(box.latest_tree("S1", "logical"))
    assert (p["f"], p["a"]) == ("b", "f")                       # stated parents kept
    assert (p["b"], p["z"]) == ("source:S1", "source:S1")       # roots belong to their source (derived)
    assert p["o"] == "unlinked:S1"                              # parent missing from the listing: no trustworthy link
    assert sorted(k for k in ("c1", "c2") if p[k] == "unlinked:S1") and p["unlinked:S1"] == "source:S1"
    for k in ("c1", "c2"):
        assert p[k] in ("unlinked:S1", "c1", "c2")              # the cut node is unlinked, the other keeps its stated parent


def test_no_unlinked_group_when_every_node_is_linked(monkeypatch):
    MemoryStore().apply(monkeypatch)
    b = api.discovery_box(FakeDb())
    b.run_discovery_from_nodes("S1", [n("b"), n("f", "b")])
    ids = [x.external_id for x in b.latest_tree("S1", "logical").nodes]
    assert ids == ["source:S1", "b", "f"]


def test_a_vendor_id_that_clashes_with_a_derived_id_keeps_both_nodes():
    tree = engine.build_tree([n("source:S1"), n("b")])
    out = engine.logical_view("S1", tree)
    ids = [x.external_id for x in out]
    assert "~source:S1" in ids and "source:S1" in ids and len(ids) == len(set(ids)) == 3


def test_a_missing_node_stays_visible_in_both_views(box):
    box.run_discovery_from_nodes("S1", [x for x in NODES if x.external_id != "a"])
    for view in ("physical", "logical"):
        by = {x.external_id: x for x in box.latest_tree("S1", view).nodes}
        assert by["a"].status == "missing"


def test_the_logical_view_is_deterministic(box):
    assert box.latest_tree("S1", "logical") == box.latest_tree("S1", "logical")


@pytest.mark.parametrize("view", ["", "Logical", "system", None, 1])
def test_an_unknown_view_is_422_before_any_database_call(view):
    with pytest.raises(DiscoveryError) as e:
        api.discovery_box(FakeDb()).latest_tree("S1", view)
    assert (e.value.status, e.value.code) == (422, "VIEW_INVALID")
