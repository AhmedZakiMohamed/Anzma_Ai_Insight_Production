"""Discovery classification against the synthetic fixtures in tests/fixtures/discovery/. Expectations were written from
docs/plans/specs/discovery/classification-rules.md (not read off the engine). Pure: no database, no network."""
import importlib
import random
import threading

import pytest

from app.boxes.discovery.impl import classify
from app.boxes.discovery.types import RawNode
from tests.fixtures.discovery import large_tree

SCENARIOS = ("single_building", "multi_building", "bacnet_flat", "empty_folders", "odd_names", "cycles", "orphan", "safety", "large_tree")
STATE = {"auto": classify.AUTO, "review": classify.REVIEW}


def load(name):
    if name == "large_tree":
        return large_tree.build(), [], False
    m = importlib.import_module(f"tests.fixtures.discovery.{name}")
    return m.CASE, getattr(m, "ASSETS", []), getattr(m, "MULTI", False)


def run(case, assets):
    return classify.classify_nodes([RawNode(e, p, t, n, path, 0) for e, p, t, n, path, *_ in case], assets)


def band(confidence):
    return "high" if confidence >= classify.THRESHOLD else "low" if confidence > 0 else "zero"


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_node_gets_the_documented_kind_band_state_and_safety(name):
    case, assets, multi = load(name)
    rows, got_multi = run(case, assets)
    assert len({c[0] for c in case}) == len(case) == len(rows)   # no node dropped or duplicated
    assert {r["external_id"]: (r["kind"], band(r["confidence"]), r["state"], r["safety"]) for r in rows} == \
        {e: (k, b, STATE[s], f) for e, _, _, _, _, k, b, s, f in case}
    assert got_multi == multi


@pytest.mark.parametrize("name", SCENARIOS)
def test_same_input_same_output_in_any_order(name):
    case, assets, _ = load(name)
    shuffled = list(case)
    random.Random(7).shuffle(shuffled)
    assert run(case, assets) == run(case, assets) == run(shuffled, assets) == run(case[::-1], assets)


@pytest.mark.parametrize("name", SCENARIOS)
def test_unknown_nodes_and_low_confidence_safety_nodes_need_review(name):
    rows, _ = run(*load(name)[:2])
    assert all(r["state"] == classify.REVIEW for r in rows if r["kind"] == "unknown" or r["safety"] and r["confidence"] < classify.THRESHOLD)


def test_large_tree_size():
    assert 1_900 <= len(large_tree.build()) <= 2_100


@pytest.mark.parametrize("name", ["cycles", "orphan"])
def test_cycle_and_orphan_finish(name):
    worker = threading.Thread(target=run, args=load(name)[:2], daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
