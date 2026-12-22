"""Test data must never be shown as a customer site's: a run records it, a box with the switch off does not see it, and it is
never compared with live data (owner decision 2026-12-22)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery_class import ClassStore  # noqa: E402

LAB, LIVE = "lab_restored_backup", "live_customer_site"


def node(ext):
    return {"external_id": ext, "parent_external_id": None, "asset_type": "device", "name": ext, "location": None,
            "holds_points": False, "point_count": 0, "unmapped": False}


@pytest.fixture
def world(monkeypatch):
    store = ClassStore().apply(monkeypatch)
    by_origin = {}
    monkeypatch.setattr("app.boxes.db.api.latest_snapshot", lambda cur, sid, origin: by_origin.get(origin) and {"snapshot_pk": origin, "complete": True})
    monkeypatch.setattr("app.boxes.db.api.inventory_nodes", lambda cur, sid, pk: by_origin[pk])
    by_origin.update({LAB: [node("test-item")], LIVE: [node("real-item")]})
    return store, api.discovery_box(FakeDb(), accept_test_data=True), api.discovery_box(FakeDb())


def test_a_run_from_test_data_says_so_and_a_live_run_does_not(world):
    _, on, _ = world
    assert on.run_discovery_from_inventory("S1", evidence_origin=LAB).test_data is True
    assert on.latest_tree("S1").run.test_data is True
    assert on.run_discovery_from_inventory("S1").test_data is False


def test_with_the_switch_off_test_runs_and_their_proposals_are_not_seen(world):
    _, on, off = world
    on.run_discovery_from_inventory("S1", evidence_origin=LAB)
    on.classify_latest("S1")
    for call in (off.latest_tree, off.proposals, off.latest_classification):
        with pytest.raises(DiscoveryError):
            call("S1")
    assert off.source_health("S1").run is None and off.single_building_run("S1") is None
    assert on.latest_tree("S1").nodes[0].external_id == "test-item"


def test_live_data_is_never_compared_with_test_data(world):
    _, on, off = world
    on.run_discovery_from_inventory("S1", evidence_origin=LAB)
    run = on.run_discovery_from_inventory("S1")
    assert (run.new_count, run.missing_count) == (1, 0)
    assert [n.external_id for n in off.latest_tree("S1").nodes] == ["real-item"]
