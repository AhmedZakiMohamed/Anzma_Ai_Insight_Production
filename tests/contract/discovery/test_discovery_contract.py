"""Contract of the Discovery box (api.py): the method shapes, the real box over an in-memory store (no database, no SQL), and the
fake in tests/fakes/discovery.py. The SQL of the DB box's discovery functions is NOT run here (static check only)."""
import inspect
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import FakeDiscovery, MemoryStore  # noqa: E402

METHODS = {"run_discovery_from_nodes": ["self", "source_code", "nodes", "unmapped_points"],
           "run_discovery_from_inventory": ["self", "source_code", "evidence_origin"],
           "latest_tree": ["self", "source_code", "view"], "create_assets": ["self", "source_code", "user_id"],
           "diff_runs": ["self", "source_code", "base_run_id", "other_run_id"],
           "gaps": ["self", "source_code"], "health": ["self"], "site_tree": ["self", "source_codes"],
           "place_item": ["self", "source_code", "external_id", "user_id", "site_sources", "parent_source", "parent_external_id", "system",
                          "confirmed"],
           "confirm_safety": ["self", "source_code", "external_id", "user_id", "confirmed"]}


def n(ext, parent=None, *, points=1, complete=True):
    return RawNode(ext, parent, "folder", f"name-{ext}", f"/{ext}", points, complete)


@pytest.fixture
def store(monkeypatch):
    return MemoryStore().apply(monkeypatch)


@pytest.fixture
def box(store):
    return api.discovery_box(FakeDb())


def test_version_and_method_shapes_match_the_fake():
    assert api.CONTRACT_VERSION == "2.1.0"
    for name, params in METHODS.items():
        assert list(inspect.signature(getattr(api.DiscoveryAPI, name)).parameters) == params
        assert list(inspect.signature(getattr(FakeDiscovery, name)).parameters) == params


def test_first_run_stores_tree_raw_nodes_and_one_audit_line(box, store, caplog):
    nodes = [n("a"), n("b", "a", points=0), n("c", "gone")]
    with caplog.at_level(logging.INFO, logger="anzma.discovery"):
        run = box.run_discovery_from_nodes("S1", nodes)
    assert (run.run_id, run.source_code, run.complete, run.node_count, run.new_count, run.missing_count, run.gap_count) == (1, "S1", True, 3, 3, 0, 2)
    tree = box.latest_tree("S1")
    assert tree.run == run and [x.external_id for x in tree.nodes] == ["a", "b", "c"]
    assert {g.external_id: g.reason for g in box.gaps("S1")} == {"b": "no_data", "c": "orphan_parent_missing"}
    assert len(store.audits) == 1 and store.audits[0][1]["message"] == "auto-approved by discovery"
    assert store.audits[0][1]["run_id"] == 1
    assert "name-a" not in caplog.text and "auto-approved by discovery" in caplog.text


def test_second_run_diffs_and_keeps_what_disappeared(box):
    box.run_discovery_from_nodes("S1", [n("a"), n("b", "a"), n("c", "a")])
    run = box.run_discovery_from_nodes("S1", [n("a"), n("b", "a", points=5), n("d", "a")])
    assert (run.new_count, run.changed_count, run.missing_count) == (1, 1, 1)
    status = {x.external_id: x.status for x in box.latest_tree("S1").nodes}
    assert status == {"a": "active", "b": "active", "c": "missing", "d": "active"}
    diff = box.diff_runs("S1")
    assert (diff.new, diff.changed, diff.missing) == (("d",), ("b",), ("c",))
    assert box.diff_runs("S1", 1, 2) == diff
    assert box.gaps("S1") == []   # a missing node is not a gap entry


def test_an_empty_second_listing_marks_everything_missing_and_deletes_nothing(box):
    box.run_discovery_from_nodes("S1", [n("a"), n("b", "a")])
    box.run_discovery_from_nodes("S1", [])
    assert {x.status for x in box.latest_tree("S1").nodes} == {"missing"}


def test_run_from_inventory_uses_the_stored_snapshot_and_its_mapping(monkeypatch):
    rows = [{"external_id": "d1", "asset_type": "device", "name": "D1", "parent_external_id": None, "location": "/d1",
             "point_count": 4, "unmapped": True},
            {"external_id": "d2", "asset_type": "device", "name": "D2", "parent_external_id": "d1", "location": "/d1/d2",
             "point_count": 2, "unmapped": False}]
    snaps = {1: ({"snapshot_pk": 9, "complete": True}, rows)}
    box = api.discovery_box(FakeDb())
    MemoryStore(snapshots=snaps).apply(monkeypatch)
    run = box.run_discovery_from_inventory("S1")
    assert run.node_count == 2 and run.gap_count == 1
    assert [(g.external_id, g.reason) for g in box.gaps("S1")] == [("d1", "unmapped_points")]
    MemoryStore(snapshots={1: ({"snapshot_pk": 9, "complete": False}, rows)}).apply(monkeypatch)
    partial = box.run_discovery_from_inventory("S1")
    assert partial.complete is False and {(g.external_id, g.reason) for g in box.gaps("S1")} == {
        ("d1", "discovery_incomplete"), ("d1", "unmapped_points"), ("d2", "discovery_incomplete")}


def expect(code, status, call):
    with pytest.raises(DiscoveryError) as err:
        call()
    assert (err.value.code, err.value.status) == (code, status)


def test_typed_errors(box, store):
    expect("SOURCE_NOT_FOUND", 404, lambda: box.run_discovery_from_nodes("nope", []))
    expect("SOURCE_NOT_FOUND", 404, lambda: box.latest_tree(""))
    expect("NODES_INVALID", 422, lambda: box.run_discovery_from_nodes("S1", [n("a"), n("a")]))
    expect("NO_DISCOVERY_RUN", 404, lambda: box.latest_tree("S1"))
    expect("NO_DISCOVERY_RUN", 404, lambda: box.gaps("S1"))
    expect("NO_INVENTORY", 404, lambda: box.run_discovery_from_inventory("S1"))
    expect("EVIDENCE_ORIGIN_INVALID", 422, lambda: box.run_discovery_from_inventory("S1", evidence_origin="demo"))
    box.run_discovery_from_nodes("S1", [n("a")])
    expect("NO_DISCOVERY_RUN", 404, lambda: box.diff_runs("S1"))        # one run is not enough
    expect("RUN_SELECTION_INVALID", 422, lambda: box.diff_runs("S1", 1))
    expect("RUN_NOT_FOUND", 404, lambda: box.diff_runs("S1", 1, 99))
    assert len(store.runs) == 1                                          # no refused call stored anything


def test_a_run_of_another_source_is_not_reachable(monkeypatch):
    store = MemoryStore(sources={"S1": 1, "S2": 2}).apply(monkeypatch)
    box = api.discovery_box(FakeDb())
    box.run_discovery_from_nodes("S1", [n("a")])
    box.run_discovery_from_nodes("S2", [n("a")])
    expect("RUN_NOT_FOUND", 404, lambda: box.diff_runs("S2", 1, 2))


def test_schema_missing_and_database_down_are_typed_503s(monkeypatch):
    MemoryStore(schema_ready=False).apply(monkeypatch)
    expect("DISCOVERY_SCHEMA_NOT_APPLIED", 503, lambda: api.discovery_box(FakeDb()).latest_tree("S1"))
    assert api.discovery_box(FakeDb()).health()["status"] == "down"
    down = api.discovery_box(FakeDb(down=True))
    expect("SERVICE_UNAVAILABLE", 503, lambda: down.latest_tree("S1"))
    health = down.health()
    assert health["status"] == "down" and health["checks"][0]["message"] == "DbUnavailable" and health["contract_version"] == "2.1.0"


def test_health_ok_when_the_schema_is_there(box):
    h = box.health()
    assert h["box"] == "discovery" and h["status"] == "ok" and h["checks"][0]["ok"] is True


def test_the_fake_records_calls_and_can_fail():
    fake = FakeDiscovery()
    assert fake.gaps("x") == [] and fake.calls[0][0] == "gaps"
    expect("NO_DISCOVERY_RUN", 404, lambda: FakeDiscovery(fail_with=DiscoveryError(404, "NO_DISCOVERY_RUN", "m")).latest_tree("x"))


def test_a_cycle_is_cut_flagged_and_reported_through_the_box(box):
    box.run_discovery_from_nodes("S1", [n("a", "c"), n("b", "a"), n("c", "b")])
    tree = {x.external_id: x for x in box.latest_tree("S1").nodes}
    assert tree["a"].parent_external_id is None and tree["a"].gap_reasons == ("parent_cycle",)
    assert [(g.external_id, g.reason) for g in box.gaps("S1")] == [("a", "parent_cycle")]


def test_a_node_can_carry_several_reasons_and_gaps_returns_one_per_reason(box):
    run = box.run_discovery_from_nodes("S1", [n("o", "gone", points=0)])
    assert run.gap_count == 2
    assert [(g.external_id, g.reason) for g in box.gaps("S1")] == [("o", "orphan_parent_missing"), ("o", "no_data")]


def test_returned_missing_and_new_are_told_apart_across_three_runs(box):
    box.run_discovery_from_nodes("S1", [n("a"), n("b", "a"), n("c", "a")])
    second = box.run_discovery_from_nodes("S1", [n("a")])           # b and c go missing
    assert (second.missing_count, second.new_count, second.returned_count) == (2, 0, 0)
    assert box.diff_runs("S1").missing == ("b", "c")                 # diff.missing = went missing in that run
    third = box.run_discovery_from_nodes("S1", [n("a"), n("b", "a"), n("z", "a")])
    assert (third.new_count, third.returned_count, third.missing_count) == (1, 1, 1)   # missing_count = still missing: c
    diff = box.diff_runs("S1")
    assert (diff.new, diff.returned, diff.missing) == (("z",), ("b",), ())
    fourth = box.run_discovery_from_nodes("S1", [n("a"), n("b", "a"), n("z", "a")])
    assert (fourth.new_count, fourth.returned_count, fourth.missing_count) == (0, 0, 1)   # c stays missing, not "missing again"
    assert box.diff_runs("S1", 2, 3) == diff


def inv(**over):
    return {"external_id": "d1", "asset_type": "device", "name": "D1", "parent_external_id": None, "location": "/d1",
            "point_count": 1, "unmapped": False, **over}


def test_empty_strings_in_inventory_rows_do_not_fail_the_run(monkeypatch):
    rows = [inv(name="", location="", parent_external_id="", asset_type=""), inv(external_id="d2")]
    MemoryStore(snapshots={1: ({"snapshot_pk": 9, "complete": True}, rows)}).apply(monkeypatch)
    box = api.discovery_box(FakeDb())
    assert box.run_discovery_from_inventory("S1").node_count == 2
    d1 = {x.external_id: x for x in box.latest_tree("S1").nodes}["d1"]
    assert (d1.name, d1.path, d1.parent_external_id, d1.vendor_type, d1.gap_reasons) == (None, None, None, "unknown", ())


def test_an_empty_external_id_in_inventory_still_refuses(monkeypatch):
    MemoryStore(snapshots={1: ({"snapshot_pk": 9, "complete": True}, [inv(external_id="")])}).apply(monkeypatch)
    expect("NODES_INVALID", 422, lambda: api.discovery_box(FakeDb()).run_discovery_from_inventory("S1"))


def test_more_than_50000_inventory_nodes_are_refused_through_the_inventory_path(monkeypatch):
    rows = [inv(external_id=f"d{i}") for i in range(50_001)]    # 50_001 = what the DB read returns at most
    store = MemoryStore(snapshots={1: ({"snapshot_pk": 9, "complete": True}, rows)}).apply(monkeypatch)
    expect("TOO_MANY_NODES", 422, lambda: api.discovery_box(FakeDb()).run_discovery_from_inventory("S1"))
    assert store.runs == []


class RecordingDb(FakeDb):
    """FakeDb whose connections count commits and remember they were closed."""

    def _open(self):
        conn = super()._open()
        conn.commits = 0
        conn.commit = lambda: setattr(conn, "commits", conn.commits + 1)
        return conn


def test_a_failure_part_way_through_a_run_never_commits_and_releases_the_connection(monkeypatch):
    store = MemoryStore().apply(monkeypatch)

    def boom(*args, **kwargs):
        raise RuntimeError("insert failed")
    monkeypatch.setattr("app.boxes.db.api.insert_discovery_audit", boom)
    db = RecordingDb()
    with pytest.raises(RuntimeError):
        api.discovery_box(db).run_discovery_from_nodes("S1", [n("a")])
    conn = db.opened[0]
    assert conn.commits == 0 and conn.closed is True     # the real rollback is the database's: closing an uncommitted connection
    assert len(store.runs) == 1                           # the stand-in has no transactions: the half-written run is still there
    monkeypatch.setattr("app.boxes.db.api.insert_discovery_audit", lambda *a, **k: (_ for _ in ()).throw(api.DiscoveryError(500, "X", "m")))
    with pytest.raises(api.DiscoveryError):
        api.discovery_box(db).run_discovery_from_nodes("S1", [n("a")])
    assert db.opened[1].commits == 0 and db.opened[1].closed is True


def test_a_database_error_during_a_run_is_a_typed_503_and_never_commits(monkeypatch):
    MemoryStore().apply(monkeypatch)
    from app.boxes.db.api import DbUnavailable

    def down(*args, **kwargs):
        raise DbUnavailable()
    monkeypatch.setattr("app.boxes.db.api.insert_discovery_nodes", down)
    db = RecordingDb()
    expect("SERVICE_UNAVAILABLE", 503, lambda: api.discovery_box(db).run_discovery_from_nodes("S1", [n("a")]))
    assert db.opened[0].commits == 0 and db.opened[0].closed is True
