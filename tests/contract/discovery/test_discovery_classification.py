"""Slice 3 through the real box over an in-memory store (no database, no SQL): classify_latest, proposals, decide, retention, audit."""
import inspect
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import FakeDiscovery  # noqa: E402
from fakes.discovery_class import ClassStore  # noqa: E402

METHODS = {"classify_latest": ["self", "source_code"], "proposals": ["self", "source_code", "state"],
           "decide": ["self", "proposal_id", "approve", "decided_by"]}
ASSETS = [{"asset_id": 11, "asset_code": "AHU-01", "name": "Air Handler 1"}]


def n(ext, vtype, name, parent=None, path=None):
    return RawNode(ext, parent, vtype, name, path, 1)


NODES = [n("b", "building", "HQ"), n("f", "floor", "Level 1", "b"), n("a", "AHU", "AHU 01", "b"), n("s", "object", "Smoke Lobby", "f"),
         n("z", "object", "Lobby", "f"), n("h", "sensor", "Smoke 2", "f")]   # s: safety, weak (0.80); h: safety, strong (0.90)


@pytest.fixture
def store(monkeypatch):
    return ClassStore(assets=ASSETS).apply(monkeypatch)


@pytest.fixture
def box(store):
    b = api.discovery_box(FakeDb())
    b.run_discovery_from_nodes("S1", NODES)
    return b


def expect(code, status, fn):
    with pytest.raises(DiscoveryError) as exc:
        fn()
    assert (exc.value.code, exc.value.status) == (code, status)


def test_method_shapes_match_the_fake_and_the_version_is_bumped():
    assert api.CONTRACT_VERSION == "1.8.0"
    for name, params in METHODS.items():
        assert list(inspect.signature(getattr(api.DiscoveryAPI, name)).parameters) == params
        assert list(inspect.signature(getattr(FakeDiscovery, name)).parameters) == params


def test_classify_latest_stores_one_proposal_per_node_and_one_audit_line(box, store, caplog):
    store.audits.clear()
    with caplog.at_level(logging.INFO, logger="anzma.discovery"):
        run = box.classify_latest("S1")
    assert (run.node_count, run.auto_approved_count, run.needs_review_count, run.building_id, run.multi_building) == (6, 4, 2, 7, False)
    got = {p.external_id: p for p in box.proposals("S1")}
    assert {k: (v.kind, v.state, v.safety) for k, v in got.items()} == {
        "b": ("building", "auto_approved", False), "f": ("floor", "auto_approved", False), "a": ("equipment", "auto_approved", False),
        "s": ("zone", "needs_review", True), "z": ("zone", "needs_review", False), "h": ("point", "auto_approved", True)}
    assert [(c.asset_id, c.score) for c in got["a"].asset_candidates] == [(11, 1.0)]
    assert len(store.audits) == 1 and store.audits[0][1]["message"] == "auto-approved by discovery (safety item)"
    assert store.audits[0][1]["counts"] == {"nodes": 6, "auto_approved": 4, "needs_review": 2, "safety": 2}
    assert "Smoke 2" not in caplog.text and "HQ" not in str(store.audits)
    assert [p.external_id for p in box.proposals("S1", "needs_review")] == ["s", "z"]


def test_it_proposes_only_and_never_writes_core(box, store):
    box.classify_latest("S1")
    assert set(store.reads) == {"source_building_id", "building_assets"}   # the only Core access is these two reads


def test_multi_building_source_is_flagged(store):
    box = api.discovery_box(FakeDb())
    box.run_discovery_from_nodes("S1", [n("b1", "building", "A"), n("b2", "building", "B")])
    assert box.classify_latest("S1").multi_building
    assert {p.state for p in box.proposals("S1")} == {"needs_review"}


def test_decide_records_the_user_and_an_audit_row(box, store):
    box.classify_latest("S1")
    store.audits.clear()
    got = {p.external_id: p for p in box.proposals("S1")}
    done = box.decide(got["z"].proposal_id, True, 42)
    assert (done.state, done.decided_by, done.decided_at is not None) == ("approved", 42, True)
    rejected = box.decide(got["s"].proposal_id, False, 43)
    assert (rejected.state, rejected.decided_by) == ("rejected", 43)
    assert [(a[1]["actor"], a[1]["action"], a[1]["counts"]) for a in store.audits] == [
        ("user:42", "proposal_approved", {"proposal_id": got["z"].proposal_id, "user_id": 42, "class_run_id": 1, "external_id": "z", "safety": got["z"].safety}),
        ("user:43", "proposal_rejected", {"proposal_id": got["s"].proposal_id, "user_id": 43, "class_run_id": 1, "external_id": "s", "safety": got["s"].safety})]
    assert got["s"].safety and not got["z"].safety
    assert {p.external_id for p in box.proposals("S1", "rejected")} == {"s"}   # a rejected item stays visible


def test_decide_refuses_a_proposal_replaced_by_a_newer_classification(box):
    box.classify_latest("S1")
    old = next(p.proposal_id for p in box.proposals("S1") if p.state == "needs_review")
    box.classify_latest("S1")   # finishes after the caller listed the proposals
    expect("PROPOSAL_NOT_CURRENT", 409, lambda: box.decide(old, True, 1))
    assert not {p.state for p in box.proposals("S1")} & {"approved", "rejected"}   # nothing was decided


def test_latest_classification_names_the_discovery_run_it_was_made_from(box):
    expect("NO_CLASSIFICATION", 404, lambda: box.latest_classification("S1"))
    made = box.classify_latest("S1")
    assert box.latest_classification("S1") == made and made.run_id == box.latest_tree("S1").run.run_id
    expect("SOURCE_NOT_FOUND", 404, lambda: box.latest_classification("NOPE"))


def test_a_strong_safety_item_is_auto_approved_with_the_safety_flag_and_a_weak_one_needs_review(box):
    box.classify_latest("S1")
    got = {p.external_id: p for p in box.proposals("S1")}
    assert (got["h"].state, got["h"].safety) == ("auto_approved", True)
    assert (got["s"].state, got["s"].safety) == ("needs_review", True)
    expect("PROPOSAL_NOT_REVIEWABLE", 409, lambda: box.decide(got["h"].proposal_id, True, 1))


def test_decide_refuses_auto_approved_decided_unknown_and_bad_input(box):
    box.classify_latest("S1")
    got = {p.external_id: p for p in box.proposals("S1")}
    expect("PROPOSAL_NOT_REVIEWABLE", 409, lambda: box.decide(got["b"].proposal_id, True, 1))
    box.decide(got["z"].proposal_id, True, 1)
    expect("PROPOSAL_NOT_REVIEWABLE", 409, lambda: box.decide(got["z"].proposal_id, False, 2))
    expect("PROPOSAL_NOT_FOUND", 404, lambda: box.decide(9999, True, 1))
    expect("PROPOSAL_NOT_FOUND", 404, lambda: box.decide(0, True, 1))
    expect("DECIDED_BY_INVALID", 422, lambda: box.decide(got["s"].proposal_id, True, 0))
    expect("DECIDED_BY_INVALID", 422, lambda: box.decide(got["s"].proposal_id, True, "1"))
    expect("DECIDED_BY_INVALID", 422, lambda: box.decide(got["s"].proposal_id, True, 2**63))
    expect("DECISION_INVALID", 422, lambda: box.decide(got["s"].proposal_id, "yes", 1))
    assert box.proposals("S1", "needs_review")[0].external_id == "s"   # nothing changed


def test_typed_errors_for_unknown_source_no_run_no_classification_bad_state_and_schema(box, store, monkeypatch):
    expect("SOURCE_NOT_FOUND", 404, lambda: box.classify_latest("nope"))
    expect("NO_CLASSIFICATION", 404, lambda: box.proposals("S1"))
    expect("STATE_INVALID", 422, lambda: box.proposals("S1", "bogus"))
    store.sources["S2"] = 2
    expect("NO_DISCOVERY_RUN", 404, lambda: box.classify_latest("S2"))
    store.class_schema_ready = False
    expect("DISCOVERY_SCHEMA_NOT_APPLIED", 503, lambda: box.classify_latest("S1"))
    expect("DISCOVERY_SCHEMA_NOT_APPLIED", 503, lambda: box.decide(1, True, 1))


def test_retention_keeps_the_newest_20_runs_and_deletes_no_node(box, store):
    for _ in range(23):
        box.classify_latest("S1")
    assert [r["class_run_id"] for r in store.class_runs] == list(range(4, 24))
    assert {p["class_run_id"] for p in store.proposals} == set(range(4, 24))
    assert len(box.latest_tree("S1").nodes) == 6   # the discovery tree is untouched


def test_classification_is_repeatable(box):
    box.classify_latest("S1")
    first = [(p.external_id, p.kind, p.confidence, p.reason, p.state) for p in box.proposals("S1")]
    box.classify_latest("S1")
    assert [(p.external_id, p.kind, p.confidence, p.reason, p.state) for p in box.proposals("S1")] == first


def test_a_decision_made_between_the_read_and_the_update_is_refused(box, store, monkeypatch):
    box.classify_latest("S1")
    pid = next(p.proposal_id for p in box.proposals("S1") if p.external_id == "z")
    stale = store.lock_proposal(None, pid)                     # a copy that still says needs_review
    box.decide(pid, True, 1)
    monkeypatch.setattr("app.boxes.db.api.lock_proposal", lambda cur, i: stale)
    expect("PROPOSAL_NOT_REVIEWABLE", 409, lambda: box.decide(pid, False, 2))
    assert next(p for p in box.proposals("S1") if p.proposal_id == pid).state == "approved"


def decided(box, ext):
    return next(p for p in box.proposals("S1") if p.external_id == ext)


def test_a_new_classification_run_carries_decisions_when_the_kind_is_unchanged(box):
    box.classify_latest("S1")
    box.decide(decided(box, "z").proposal_id, True, 42)
    box.decide(decided(box, "s").proposal_id, False, 43)
    box.classify_latest("S1")
    z, s = decided(box, "z"), decided(box, "s")
    assert (z.state, z.decided_by, z.decided_at is not None) == ("approved", 42, True)
    assert (s.state, s.decided_by) == ("rejected", 43) and s.safety
    assert box.classify_latest("S1").needs_review_count == 0


def test_a_changed_kind_drops_the_old_decision_also_for_a_safety_node(box):
    box.classify_latest("S1")
    box.decide(decided(box, "z").proposal_id, True, 42)
    box.decide(decided(box, "s").proposal_id, True, 42)
    box.run_discovery_from_nodes("S1", [n("b", "building", "HQ"), n("f", "floor", "Level 1", "b"), n("a", "AHU", "AHU 01", "b"),
                                        n("s", "folder", "Smoke 1", "f"), n("z", "building", "Lobby", "f")])
    box.classify_latest("S1")
    assert (decided(box, "z").kind, decided(box, "z").state, decided(box, "z").decided_by) == ("building", "needs_review", None)
    assert (decided(box, "s").kind, decided(box, "s").state, decided(box, "s").decided_by) == ("folder", "auto_approved", None)   # strong now, no longer reviewed


def test_nothing_decided_means_nothing_carried(box):
    box.classify_latest("S1")
    first = [(p.external_id, p.state, p.decided_by) for p in box.proposals("S1")]
    box.classify_latest("S1")
    assert [(p.external_id, p.state, p.decided_by) for p in box.proposals("S1")] == first


def test_the_audit_says_auto_approved_only_when_something_was_auto_approved(store):
    box = api.discovery_box(FakeDb())
    box.run_discovery_from_nodes("S1", [n("z", "object", "Lobby")])   # zone by name 0.80: review only
    store.audits.clear()
    assert box.classify_latest("S1").auto_approved_count == 0
    assert store.audits[0][1]["message"] == "classified by discovery"


def test_decide_takes_the_source_lock_before_the_proposal_lock(box, store):
    box.classify_latest("S1")
    store.events.clear()
    box.decide(decided(box, "z").proposal_id, True, 1)
    assert store.events == ["proposal_read", "source_lock", "proposal_lock", "set_state"]


def test_a_classification_cannot_read_decisions_while_a_decision_is_in_flight(box, store):
    from fakes.discovery_class import Blocked
    box.classify_latest("S1")
    store.locks.clear()
    seen = []

    def classification_tries_now():   # runs between the decision's lock and its commit
        try:
            box.classify_latest("S1")
        except Blocked:
            seen.append("blocked")

    store.on_update, store.enforce = classification_tries_now, True
    box.decide(decided(box, "z").proposal_id, True, 7)
    store.on_update, store.enforce = None, False
    store.locks.clear()
    assert seen == ["blocked"]
    box.classify_latest("S1")                      # after the decision: it is read and carried
    assert (decided(box, "z").state, decided(box, "z").decided_by) == ("approved", 7)


def test_single_building_run_is_the_latest_run_only_when_its_classification_found_one_building(box, store):
    assert box.single_building_run("S1") is None                                   # a run, not classified yet
    box.classify_latest("S1")
    latest = box.latest_tree("S1").run.run_id
    assert box.single_building_run("S1") == latest
    box.run_discovery_from_nodes("S1", NODES + [n("b2", "building", "Annex")])
    assert box.single_building_run("S1") is None                                   # classification of an older run
    box.classify_latest("S1")
    assert box.latest_classification("S1").multi_building and box.single_building_run("S1") is None
    expect("SOURCE_NOT_FOUND", 404, lambda: box.single_building_run("NOPE"))


def test_source_health_reads_no_tree_and_no_proposals(box, store, monkeypatch):
    from app.boxes.db import api as db_api
    box.classify_latest("S1")
    for name in ("discovery_tree_nodes", "class_proposals"):
        monkeypatch.setattr(db_api, name, lambda *a: pytest.fail("source_health must not read " + name))
    h = box.source_health("S1")
    assert h.classification == "ok" and h.run.node_count == len(NODES)


def test_a_building_no_longer_listed_still_counts_because_its_nodes_are_still_shown(store):
    box = api.discovery_box(FakeDb())
    box.run_discovery_from_nodes("S1", [n("b1", "building", "A"), n("b2", "building", "B"), n("f2", "floor", "L1", "b2")])
    box.run_discovery_from_nodes("S1", [n("b1", "building", "A")])   # building B stops being listed; the tree keeps it as missing
    assert {x.external_id for x in box.latest_tree("S1").nodes if x.status == "missing"} == {"b2", "f2"}
    assert box.classify_latest("S1").multi_building and box.single_building_run("S1") is None
