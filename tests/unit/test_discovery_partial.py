"""A partial (incomplete) listing proves nothing about removal. The real Discovery box over an in-memory store."""
from __future__ import annotations

from dataclasses import replace
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # tests/ (for fakes)
from app.boxes.discovery.api import DiscoveryError, RawNode, discovery_box  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402


def node(ext, parent=None, *, points=1):
    return RawNode(ext, parent, "thing", f"name {ext}", None, points, True)


def partial(*nodes):
    return [replace(n, listing_complete=False) for n in nodes]


@pytest.fixture
def store(monkeypatch):
    return MemoryStore(sources={"A": 1}).apply(monkeypatch)


@pytest.fixture
def box(store):
    return discovery_box(FakeDb())


def status(box):
    return {n.external_id: n.status for n in box.latest_tree("A").nodes}


def test_a_partial_listing_marks_nothing_missing(box):
    box.run_discovery_from_nodes("A", [node("p"), node("c", "p"), node("quiet")])
    run = box.run_discovery_from_nodes("A", partial(node("c", "p")), unmapped_points={})
    assert (run.complete, run.node_count, run.new_count, run.changed_count, run.missing_count) == (False, 3, 0, 0, 0)
    assert status(box) == {"p": "active", "c": "active", "quiet": "active"}
    tree = {n.external_id: n for n in box.latest_tree("A").nodes}
    assert tree["c"].parent_external_id == "p"   # an unlisted parent is still the parent
    assert {n.gap_reasons for n in tree.values()} == {("discovery_incomplete",)}
    assert box.diff_runs("A").missing == ()


def test_the_next_complete_run_compares_with_everything_still_known(box):
    box.run_discovery_from_nodes("A", [node("a"), node("b"), node("c")])
    box.run_discovery_from_nodes("A", partial(node("a")))
    run = box.run_discovery_from_nodes("A", [node("a"), node("b")])
    assert (run.new_count, run.returned_count, run.missing_count) == (0, 0, 1)
    assert box.diff_runs("A").missing == ("c",) and status(box)["c"] == "missing"


def test_a_partial_listing_keeps_a_missing_node_missing_until_it_is_listed(box):
    box.run_discovery_from_nodes("A", [node("a"), node("gone")])
    box.run_discovery_from_nodes("A", [node("a")])
    run = box.run_discovery_from_nodes("A", partial(node("a")))
    assert (run.missing_count, run.returned_count) == (1, 0) and status(box)["gone"] == "missing"
    run = box.run_discovery_from_nodes("A", partial(node("gone")))
    assert (run.missing_count, run.returned_count, run.new_count) == (0, 1, 0)
    assert status(box) == {"a": "active", "gone": "active"}


def test_a_kept_node_still_has_its_unmapped_points(box):
    box.run_discovery_from_nodes("A", [node("d")], unmapped_points={"d": 1})
    box.run_discovery_from_nodes("A", partial(node("other")))
    assert ("d", "unmapped_points") in {(g.external_id, g.reason) for g in box.gaps("A")}


def test_an_empty_partial_snapshot_marks_nothing_missing(box, store):
    box.run_discovery_from_nodes("A", [node("a")])
    store.snapshots[1] = ({"snapshot_pk": 1, "complete": False}, [])
    run = box.run_discovery_from_inventory("A")
    assert (run.complete, run.node_count, run.missing_count) == (False, 1, 0) and status(box) == {"a": "active"}


def test_a_partial_listing_that_would_grow_past_the_cap_is_refused_and_the_last_run_stays(box, monkeypatch):
    monkeypatch.setattr("app.boxes.discovery.impl.box.MAX_NODES", 2)
    box.run_discovery_from_nodes("A", [node("a"), node("b")])
    with pytest.raises(DiscoveryError) as refused:
        box.run_discovery_from_nodes("A", partial(node("c")))
    assert refused.value.code == "TOO_MANY_NODES"
    assert status(box) == {"a": "active", "b": "active"}
