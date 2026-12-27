"""Charts stage 3: a discovery run or a placement creates Core assets. Refusals first. The real Discovery box over an in-memory store;
the sync port is a recorder. The SQL and the whole path: tests/integration/test_asset_creation.py."""
from __future__ import annotations

from dataclasses import replace
import logging
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # tests/ (for fakes)
from app.boxes.config.api import load_settings  # noqa: E402
from app.boxes.db import api as db_api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, RawNode, discovery_box  # noqa: E402
from app.shell import container as shell  # noqa: E402
from fakes.config import FakeConfig  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402
from scripts import preview_assets  # noqa: E402

SWITCH = "ANZMA_DISCOVERY_CREATE_ASSETS"


def node(ext, role, parent=None, *, number=None, category="HVAC"):
    labels = {"role": role, "system": "BMS", "category": category if role == "device" else None, "safety": None,
              "number": number, "vendor": None}
    return RawNode(ext, parent, "thing", f"name {ext}", None, 1, True, labels)


def tree(*devices):
    return [node("b", "building", number="12"), node("f", "floor", "b", number="3"), node("r", "room", "f"), *devices]


class SyncFailed(Exception):
    def __init__(self, status, code):
        super().__init__("vendor-canary secret-canary")
        self.status, self.code = status, code


class Sync:
    def __init__(self, db, fail=None):
        self.db, self.calls, self.fail = db, [], fail or {}
        self.replays, self.replay_fail, self.accept, self.waiting = [], {}, [], {}   # waiting: calls that still find records

    def replay_unresolved(self, source_code, *, accept_test_data):
        self.accept.append(accept_test_data)
        assert all(c.closed for c in self.db.opened), "called inside an open discovery transaction"
        self.replays.append(source_code)
        if source_code in self.replay_fail:
            raise self.replay_fail[source_code]
        found = self.waiting.get(source_code, [])
        accepted, duplicate, rejected = found.pop(0) if found else (0, 0, 0)
        return {"source_code": source_code, "accepted": accepted, "duplicate": duplicate, "rejected": rejected}

    def sync_assets(self, source_code, devices, *, test_data, user_id=None):
        assert all(c.closed for c in self.db.opened), "called inside an open discovery transaction"
        self.calls.append((source_code, [d["external_id"] for d in devices], test_data, user_id))
        if source_code in self.fail:
            raise self.fail[source_code]
        return {"source_code": source_code, "counts": {"created": len(devices)},
                "devices": [{"external_id": d["external_id"], "outcome": "created", "reason": None} for d in devices]}


@pytest.fixture
def store(monkeypatch):
    s = MemoryStore(sources={"A": 1, "B": 2, "C": 3}).apply(monkeypatch)
    s.live = None   # None = derived from the stored runs
    monkeypatch.setattr(db_api, "building_source_codes", lambda cur, code: ["A", "B", "C"])
    monkeypatch.setattr(db_api, "live_discovery_run_exists",
                        lambda cur: any(not r["test_data"] for r in s.runs) if s.live is None else s.live)
    return s


def make(sync_kw=None, *, port=True, **box_kw):
    db = FakeDb()
    sync = Sync(db, **(sync_kw or {}))
    return discovery_box(db, asset_sync=sync if port else None, **box_kw), sync


def seed(box):
    """B and C have run before; nothing has been synced by them in the recorder of ``box`` (another box does it)."""
    other = discovery_box(box.db)
    other.run_discovery_from_nodes("B", [node("b-dev", "device")])   # no floor: nothing to link until placed
    other.run_discovery_from_nodes("C", tree(node("c-dev", "device", "r")))


# ---------------------------------------------------------------- the switch
def test_only_the_exact_value_1_turns_it_on():
    assert load_settings({}).discovery.create_assets is False
    for value in ("", "0", "true", "TRUE", "yes", "on", " 1", "1 "):
        assert load_settings({SWITCH: value}).discovery.create_assets is False, repr(value)
    assert load_settings({SWITCH: "1"}).discovery.create_assets is True


def test_container_passes_no_sync_when_the_switch_is_off():
    off = shell.build_container(overrides={"config": FakeConfig(load_settings({})), "db": FakeDb()})
    on = shell.build_container(overrides={"config": FakeConfig(load_settings({SWITCH: "1"})), "db": FakeDb()})
    assert off.discovery._asset_sync is None and on.discovery._asset_sync is not None


def test_without_the_port_a_run_and_a_placement_do_not_even_look(store, monkeypatch):
    for name in ("building_source_codes", "live_discovery_run_exists"):
        monkeypatch.setattr(db_api, name, lambda *a: pytest.fail("read for asset creation with the switch off"))
    box, _ = make(port=False)
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r"), node("loose", "device")))
    box.place_item("A", "loose", 7, site_sources=("A",), parent_external_id="r")
    with pytest.raises(DiscoveryError) as err:
        box.create_assets("A")
    assert err.value.code == "ASSET_CREATION_OFF"


# ---------------------------------------------------------------- a failure never touches discovery
def test_a_failing_sync_does_not_fail_the_run_or_the_placement(store, caplog):
    box, sync = make({"fail": {"A": SyncFailed(409, "TEST_DATA_PRESENT")}})
    with caplog.at_level(logging.DEBUG):
        run = box.run_discovery_from_nodes("A", tree(node("d", "device", "r"), node("loose", "device")))
        placed = box.place_item("A", "loose", 7, site_sources=("A",), parent_external_id="r")
    assert run.node_count == 5 and placed["parent_external_id"] == "r" and len(sync.calls) == 2
    assert "TEST_DATA_PRESENT" in caplog.text and "canary" not in caplog.text


def test_a_crash_while_working_out_who_qualifies_is_contained_too(store, monkeypatch, caplog):
    def boom(cur, code):
        raise RuntimeError("secret-canary")

    monkeypatch.setattr(db_api, "building_source_codes", boom)
    box, sync = make()
    assert box.run_discovery_from_nodes("A", tree(node("d", "device", "r"))).node_count == 4
    assert sync.calls == [] and "RuntimeError" in caplog.text and "canary" not in caplog.text


def test_an_unavailable_database_stops_after_one_wait_and_other_refusals_do_not(store):
    for status, code, expected in ((503, "SERVICE_UNAVAILABLE", ["A"]), (403, "SOURCE_DISABLED", ["A", "C"])):
        box, sync = make({"fail": {"A": SyncFailed(status, code)}})
        seed(box)
        box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
        assert [c[0] for c in sync.calls] == expected, code
        report = box.create_assets("A")
        c_dev = next(d for d in report["devices"] if d["external_id"] == "c-dev")
        assert (c_dev["outcome"], c_dev["reason"]) == (("not_tried", code) if status == 503 else ("created", None))
        assert next(s for s in report["sources"] if s["source_code"] == "A")["error"] == code


# ---------------------------------------------------------------- replay of refused records
def test_after_the_sync_every_source_with_a_run_is_replayed_even_with_nothing_to_link(store):
    box, sync = make()
    seed(box)   # B has no linkable device: ids linked by hand must still be picked up
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
    assert sync.replays == ["A", "B", "C"] and "B" not in [c[0] for c in sync.calls]


def test_after_a_run_replay_repeats_until_nothing_is_left_and_after_a_placement_once(store):
    box, sync = make(accept_test_data=True)
    sync.waiting["A"] = [(5000, 0, 0), (0, 3, 0), (0, 0, 2)]
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r"), node("loose", "device")))
    assert sync.replays == ["A"] * 4 and sync.accept == [True] * 4
    sync.replays.clear()
    sync.waiting["A"] = [(5000, 0, 0), (1, 0, 0)]
    box.place_item("A", "loose", 7, site_sources=("A",), parent_external_id="r")
    assert sync.replays == ["A"]


def test_the_preview_path_never_replays(store):
    box, sync = make()
    seed(box)
    box.create_assets("B")
    assert sync.replays == []


def test_a_failing_replay_never_fails_the_run_or_the_placement(store, caplog):
    box, sync = make()
    sync.replay_fail["A"] = SyncFailed(403, "SOURCE_DISABLED")
    seed(box)
    run = box.run_discovery_from_nodes("A", tree(node("d", "device", "r"), node("loose", "device")))
    placed = box.place_item("A", "loose", 7, site_sources=("A",), parent_external_id="r")
    assert run.node_count == 5 and placed["parent_external_id"] == "r" and sync.replays == ["A", "B", "C"] * 2
    assert "SOURCE_DISABLED" in caplog.text and "canary" not in caplog.text


def test_an_unavailable_database_stops_the_replays(store):
    box, sync = make()
    sync.replay_fail["A"] = SyncFailed(503, "SERVICE_UNAVAILABLE")
    seed(box)
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
    assert sync.replays == ["A"]


# ---------------------------------------------------------------- what is passed on
def test_every_source_of_the_building_qualifies_together_and_is_synced_per_source(store):
    box, sync = make()
    seed(box)
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
    # B's device has no floor: not passed on. C's run makes building 12 / floor 3 twice, which qualify resolves over all sources
    assert [(c[0], c[1], c[2], c[3]) for c in sync.calls] == [("A", ["d"], False, None), ("C", ["c-dev"], False, None)]
    sync.calls.clear()
    box.place_item("B", "b-dev", 7, site_sources=("A", "B", "C"), parent_source="A", parent_external_id="r")
    assert ("B", ["b-dev"], False, 7) in sync.calls and len(sync.calls) == 3


def test_a_confirmation_of_safety_creates_nothing(store):
    box, sync = make()
    unsafe = node("d", "device", "r")
    unsafe.labels["safety"] = True
    box.run_discovery_from_nodes("A", tree(unsafe))
    sync.calls.clear()
    box.confirm_safety("A", "d", 7)
    assert sync.calls == []


def test_one_creation_at_a_time_so_an_older_one_cannot_overwrite_a_newer_placement(store):
    box, sync = make()
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r"), node("loose", "device")))
    sync.calls.clear()
    inside, release, record = threading.Event(), threading.Event(), sync.sync_assets

    def slow(*args, **kw):
        out = record(*args, **kw)
        if not inside.is_set():
            inside.set()
            assert release.wait(10)
        return out

    sync.sync_assets = slow
    older = threading.Thread(target=box.create_assets, args=("A",))
    newer = threading.Thread(target=box.place_item, args=("A", "loose", 7), kwargs={"site_sources": ("A",), "parent_external_id": "r"})
    older.start()
    assert inside.wait(10)
    newer.start()
    newer.join(0.5)
    waited = newer.is_alive() and len(sync.calls) == 1
    release.set()
    older.join(10)
    newer.join(10)
    assert waited and [c[1] for c in sync.calls] == [["d"], ["d", "loose"]]


# ---------------------------------------------------------------- test data
def inventory_run(box, store, source):
    store.snapshots[store.sources[source]] = ({"snapshot_pk": 1, "complete": True}, [])
    return box.run_discovery_from_inventory(source, evidence_origin="lab_restored_backup")


def test_test_data_is_passed_as_the_stored_run_says_and_never_beside_a_live_run(store, monkeypatch):
    from app.boxes.discovery.impl import adapter
    monkeypatch.setattr(adapter, "nodes_from_inventory", lambda rows, complete: (tree(node("d", "device", "r")), {}))
    box, sync = make(accept_test_data=True)
    inventory_run(box, store, "A")
    assert sync.calls == [("A", ["d"], True, None)]
    sync.calls.clear()
    box.run_discovery_from_nodes("C", [node("x", "device")])   # one live run anywhere
    inventory_run(box, store, "A")
    assert sync.calls == []
    assert next(d for d in box.create_assets("A")["devices"] if d["external_id"] == "d")["reason"] == "test_data_not_allowed"


def test_a_live_run_is_passed_as_live_even_with_the_test_switch_on(store):
    box, sync = make(accept_test_data=True)
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
    assert sync.calls == [("A", ["d"], False, None)]


def test_with_the_test_switch_off_a_test_run_is_not_used(store, monkeypatch):
    from app.boxes.discovery.impl import adapter
    monkeypatch.setattr(adapter, "nodes_from_inventory", lambda rows, complete: (tree(node("d", "device", "r")), {}))
    box, sync = make()
    inventory_run(box, store, "A")
    assert sync.calls == []
    assert box.create_assets("A")["sources"][0] == {"source_code": "A", "run_id": None, "test_data": None, "error": "NO_DISCOVERY_RUN",
                                                    "counts": None}


def test_an_unknown_source_is_refused(store):
    box, _ = make()
    with pytest.raises(DiscoveryError) as err:
        box.create_assets("nope")
    assert err.value.code == "SOURCE_NOT_FOUND"


# ---------------------------------------------------------------- preview writes nothing
class Conn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.log.append(sql)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        self.log.append("COMMIT")

    def rollback(self):
        self.log.append("ROLLBACK")

    def close(self):
        self.log.append("CLOSE")


def test_the_dry_run_connection_never_commits():
    conn = Conn()
    dry = preview_assets.DryRun(conn)
    ok = dry.connection()
    ok.commit()
    ok.close()
    dry.connection().close()   # closed without a commit: undone
    dry.discard()
    assert conn.log == ["SAVEPOINT preview", "RELEASE SAVEPOINT preview", "SAVEPOINT preview", "ROLLBACK TO SAVEPOINT preview",
                        "RELEASE SAVEPOINT preview", "ROLLBACK", "CLOSE"]


def test_the_report_escapes_source_text_and_counts(capsys):
    report = {"sources": [{"source_code": "A", "run_id": 1, "test_data": False, "error": None, "counts": {}}],
              "devices": [{"source_code": "A", "external_id": "x\x1b[2J", "outcome": "not_linked", "reason": "no_floor", "device": None},
                          {"source_code": "A", "external_id": "y", "outcome": "created", "reason": None,
                           "device": {"name": "Pump‮", "category": "HVAC", "building": "12", "floor": 3, "room": "Plant"}}]}
    preview_assets.show(report)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "‮" not in out and "no_floor" in out
    assert "would be created: 1" in out and "not_linked (no_floor): 1" in out


def test_an_incomplete_listing_creates_nothing_until_it_is_complete(store):
    """Its missing part may be a second building, and a link can never be removed."""
    box, sync = make()
    partial = tree(node("d", "device", "r"))
    partial[0] = replace(partial[0], listing_complete=False)
    box.run_discovery_from_nodes("A", partial)
    assert sync.calls == []
    assert [d["reason"] for d in box.create_assets("A")["devices"]] == ["listing_incomplete"]
    box.run_discovery_from_nodes("A", tree(node("d", "device", "r")))
    assert [c[:2] for c in sync.calls] == [("A", ["d"])]
