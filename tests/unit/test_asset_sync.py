"""sync_assets (charts stage 2): what it refuses and what it writes, over an in-memory store. The SQL itself: tests/integration/test_asset_sync_store.py."""
import copy

import psycopg
import psycopg2
import psycopg2.errors
import pytest

from app.boxes.db import api as db_api
from app.boxes.ingestion.api import IngestionError, asset_sync


def device(ext="d1", **over):
    return {"external_id": ext, "name": f"name {ext}", "asset_type": "AHU", "category": "HVAC", "building": "12", "floor": 3,
            "room": "Plant", **over}


class Store:
    """The DB box's asset-sync functions over plain dicts. A commit keeps the changes; closing without one drops them."""

    def __init__(self, monkeypatch):
        self.data = {"locations": {}, "assets": {}, "mappings": {}, "audit": []}
        self.saved = copy.deepcopy(self.data)
        self.source = {"source_id": 7, "source_code": "src", "building_id": 1, "status": "ACTIVE"}
        self.ready, self.live_run, self.locks = True, False, []
        self.runs, self.codes = {False, True}, set()   # kinds of data this source has a run of; asset codes made by hand
        for name in ("asset_sync_schema_ready", "asset_sync_source", "lock_asset_sync", "live_discovery_run_exists",
                     "has_links", "source_has_run", "asset_code_in_building", "asset_sync_mapping", "asset_sync_locations", "insert_location",
                     "insert_discovered_asset", "insert_discovered_mapping", "update_discovered_asset", "insert_connector_setup_audit"):
            monkeypatch.setattr(db_api, name, getattr(self, name), raising=False)

    # provider / connection / cursor
    def connection(self, **_):
        return self

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def commit(self):
        self.saved = copy.deepcopy(self.data)

    def close(self):
        self.data = copy.deepcopy(self.saved)

    # store
    def asset_sync_schema_ready(self, cur):
        return self.ready

    def asset_sync_source(self, cur, code):
        return dict(self.source) if code == "src" else None

    def lock_asset_sync(self, cur, test_data):
        self.locks.append(test_data)

    def live_discovery_run_exists(self, cur):
        return self.live_run

    def has_links(self, cur, origin):
        return any(m["origin"] == origin for m in self.data["mappings"].values())

    def source_has_run(self, cur, source_id, test_data):
        return test_data in self.runs

    def asset_code_in_building(self, cur, building_id, code):
        return code in self.codes

    def asset_sync_mapping(self, cur, source_id, ext):
        m = self.data["mappings"].get((source_id, ext))
        if not m:
            return None
        a = self.data["assets"][m["asset_id"]]
        return {"asset_id": m["asset_id"], "origin": m["origin"], "name": a["name"], "location_id": a["location_id"], "category": a["category"]}

    def asset_sync_locations(self, cur, building_id, name):
        rows = [(i, loc) for i, loc in self.data["locations"].items() if loc["building_id"] == building_id and loc["name"].lower() == name.lower()]
        rows.sort(key=lambda r: (r[1]["name"] != name, r[0]))
        return [{"location_id": i, "floor": loc["floor"]} for i, loc in rows]

    def insert_location(self, cur, building_id, floor, name):
        key = len(self.data["locations"]) + 1
        self.data["locations"][key] = {"building_id": building_id, "floor": floor, "name": name}
        return key

    def insert_discovered_asset(self, cur, code, name, asset_type, category, location_id):
        key = len(self.data["assets"]) + 1
        self.data["assets"][key] = {"code": code, "name": name, "asset_type": asset_type, "category": category, "location_id": location_id}
        return key

    def insert_discovered_mapping(self, cur, source_id, ext, asset_id, origin):
        assert (source_id, ext) not in self.data["mappings"]
        self.data["mappings"][(source_id, ext)] = {"asset_id": asset_id, "origin": origin}

    def update_discovered_asset(self, cur, asset_id, name, location_id):
        self.data["assets"][asset_id].update(name=name, location_id=location_id)

    def insert_connector_setup_audit(self, cur, source_id, action, details):
        self.data["audit"].append((source_id, action, details))


@pytest.fixture
def store(monkeypatch):
    return Store(monkeypatch)


def sync(store, devices, *, test_data=False, **kw):
    return asset_sync(store).sync_assets("src", devices, test_data=test_data, **kw)


def outcomes(result):
    return [(d["outcome"], d["reason"]) for d in result["devices"]]


def nothing_written(store):
    return store.saved == {"locations": {}, "assets": {}, "mappings": {}, "audit": []}


def refused(store, code, devices=None, **kw):
    with pytest.raises(IngestionError) as err:
        sync(store, [device()] if devices is None else devices, **kw)
    assert err.value.code == code
    return err.value


# ---------------------------------------------------------------- refusals of the whole call
def test_unknown_source(store):
    with pytest.raises(IngestionError) as err:
        asset_sync(store).sync_assets("nope", [device()], test_data=False)
    assert (err.value.status, err.value.code) == (404, "SOURCE_NOT_FOUND") and nothing_written(store)


@pytest.mark.parametrize("status", ["DISABLED", "ERROR"])
def test_disabled_source(store, status):
    store.source["status"] = status
    refused(store, "SOURCE_DISABLED")
    assert nothing_written(store)


def test_migration_not_applied(store):
    store.ready = False
    refused(store, "ASSET_SYNC_SCHEMA_NOT_APPLIED")
    assert nothing_written(store)


def test_test_data_while_any_live_discovery_run_exists(store):
    store.live_run = True
    refused(store, "LIVE_DATA_PRESENT", test_data=True)
    assert nothing_written(store) and store.locks == [True]   # checked under the lock


def test_live_creation_while_a_test_mapping_exists(store):
    sync(store, [device("t")], test_data=True)
    before = copy.deepcopy(store.saved)
    refused(store, "TEST_DATA_PRESENT")
    assert store.saved == before


@pytest.mark.parametrize("kw, code", [({"user_id": 0}, "USER_ID_INVALID"), ({"user_id": True}, "USER_ID_INVALID"),
                                      ({"test_data": "false"}, "TEST_DATA_INVALID"), ({"test_data": None}, "TEST_DATA_INVALID")])
def test_bad_call_arguments(store, kw, code):
    refused(store, code, **kw)
    assert nothing_written(store)


def test_too_many_devices(store):
    refused(store, "TOO_MANY_DEVICES", [device()] * 50_001)


# ---------------------------------------------------------------- refusals of one device
@pytest.mark.parametrize("over", [
    {"category": None}, {"category": "BMS"}, {"category": "hvac"},
    {"floor": None}, {"floor": "3"}, {"floor": 3.0}, {"floor": True}, {"floor": 2**31},
    {"external_id": ""}, {"external_id": "x" * 129}, {"external_id": 5}, {"external_id": "a\x00"},
    {"name": "x" * 2049}, {"name": 5}, {"asset_type": ""}, {"asset_type": None}, {"asset_type": "x" * 2049},
    {"building": 12}, {"building": "x" * 129}, {"room": "x" * 129}, {"room": "\ud800"},
    {"floor": -1}, {"external_id": "a\nb"}, {"name": "a\tb"}, {"name": "a\u200fb"}, {"asset_type": "a\x1bb"}, {"building": "1\n"}, {"room": "a\u202eb"},
])
def test_invalid_device_is_refused_and_nothing_is_guessed(store, over):
    assert outcomes(sync(store, [device(**over)])) == [("refused", "invalid_input")] and nothing_written(store)


def test_a_device_that_is_not_an_object_is_refused(store):
    assert outcomes(sync(store, ["d1"])) == [("refused", "invalid_input")] and nothing_written(store)


def test_the_same_external_id_twice_writes_neither(store):
    result = sync(store, [device(), device(floor=4)])
    assert outcomes(result) == [("refused", "duplicate_external_id")] * 2 and nothing_written(store)


def test_location_name_used_on_another_floor(store):
    store.insert_location(None, 1, 9, "b12 / f3 / plant")
    store.commit()
    result = sync(store, [device()])
    assert outcomes(result) == [("refused", "location_name_used")] and not store.saved["assets"] and not store.saved["audit"]


def test_a_refused_move_changes_nothing_for_that_device(store):
    sync(store, [device()])
    store.insert_location(None, 1, 9, "B12 / F4 / Plant")
    store.commit()
    before = copy.deepcopy(store.saved)
    assert outcomes(sync(store, [device(name="new", floor=4)])) == [("refused", "location_name_used")] and store.saved == before


def test_a_hand_made_link_is_never_touched(store):
    store.data["assets"][1] = {"code": "HAND", "name": "by hand", "asset_type": "x", "category": "HVAC", "location_id": 1}
    store.data["mappings"][(7, "d1")] = {"asset_id": 1, "origin": "manual"}
    store.commit()
    before = copy.deepcopy(store.saved)
    assert outcomes(sync(store, [device()])) == [("skipped", "linked_by_hand")] and store.saved == before


def test_a_failure_part_way_writes_nothing(store, monkeypatch):
    def boom(*a):
        raise RuntimeError("audit failed")
    monkeypatch.setattr(db_api, "insert_connector_setup_audit", boom, raising=False)
    with pytest.raises(RuntimeError):
        sync(store, [device()])
    assert nothing_written(store)


@pytest.mark.parametrize("test_data", [False, True])
def test_the_source_needs_a_run_of_the_same_kind_of_data(store, test_data):
    store.runs = {not test_data}
    refused(store, "NO_MATCHING_RUN", test_data=test_data)
    assert nothing_written(store)


def test_test_data_while_a_live_link_exists(store):
    sync(store, [device()])
    before = copy.deepcopy(store.saved)
    refused(store, "LIVE_DATA_PRESENT", [device("t")], test_data=True)
    assert store.saved == before


def test_test_data_has_no_default(store):
    with pytest.raises(TypeError):
        asset_sync(store).sync_assets("src", [device()])
    assert nothing_written(store)


@pytest.mark.parametrize("code", [None, 7, "", "x" * 65, "a b", "src\n", "src\x00"])
def test_a_source_code_the_table_could_not_hold(store, code):
    with pytest.raises(IngestionError) as err:
        asset_sync(store).sync_assets(code, [device()], test_data=False)
    assert (err.value.status, err.value.code) == (422, "SOURCE_CODE_INVALID") and nothing_written(store)


def test_an_external_id_that_is_already_an_asset_code_is_not_created(store):
    store.codes = {"d1"}
    result = sync(store, [device()])
    assert outcomes(result) == [("refused", "asset_code_exists")] and result["counts"]["refused"] == 1 and nothing_written(store)


@pytest.mark.parametrize("error, status, code", [
    (psycopg2.errors.LockNotAvailable, 503, "SERVICE_UNAVAILABLE"), (psycopg.errors.LockNotAvailable, 503, "SERVICE_UNAVAILABLE"),
    (psycopg2.IntegrityError, 409, "ASSET_SYNC_CONFLICT"), (psycopg.errors.UniqueViolation, 409, "ASSET_SYNC_CONFLICT")])
def test_database_errors_are_retryable_and_write_nothing(store, monkeypatch, error, status, code):
    def boom(*a):
        raise error("driver text with a secret")
    monkeypatch.setattr(db_api, "insert_connector_setup_audit", boom, raising=False)
    with pytest.raises(IngestionError) as err:
        sync(store, [device()])
    assert (err.value.status, err.value.code, err.value.retryable) == (status, code, True) and "secret" not in err.value.message
    assert nothing_written(store)


def test_the_lock_waits_a_bounded_time():
    sent = []

    class Cursor:
        def execute(self, sql, params=None):
            sent.append(sql)

    db_api.lock_asset_sync(Cursor(), True)
    assert sent[0].startswith("SET LOCAL lock_timeout") and all(s.startswith("LOCK TABLE") for s in sent[1:]) and len(sent) == 3


# ---------------------------------------------------------------- creating
def test_create_then_repeat_changes_nothing(store):
    result = sync(store, [device(), device("d2", name=None, building=None, room=None, category="FIRE_ALARM")], user_id=4)
    assert outcomes(result) == [("created", None)] * 2 and result["counts"]["created"] == 2
    a1, a2 = store.saved["assets"].values()
    assert a1["code"] == "D7-8b53639f152c8fc6" and a2["code"] != a1["code"]
    assert (a1["name"], a1["asset_type"], a1["category"], a2["name"]) == ("name d1", "AHU", "HVAC", "d2")
    assert [loc["name"] for loc in store.saved["locations"].values()] == ["B12 / F3 / Plant", "F3"]
    assert {m["origin"] for m in store.saved["mappings"].values()} == {"discovery"}
    ((source_id, action, details),) = store.saved["audit"]
    assert (source_id, action) == (7, "discovery_asset_sync")
    assert details == {"source_code": "src", "test_data": False, "created": 2, "renamed": 0, "moved": 0, "user_id": 4}
    before = copy.deepcopy(store.saved)
    assert outcomes(sync(store, [device(), device("d2", name=None, building=None, room=None, category="FIRE_ALARM")])) == [("unchanged", None)] * 2
    assert store.saved == before


def test_rooms_differing_only_by_case_share_one_location(store):
    sync(store, [device(), device("d2", room="PLANT ")])
    assert len(store.saved["locations"]) == 1


def test_rename_and_move(store):
    sync(store, [device()])
    result = sync(store, [device(name="renamed", floor=4)])
    assert outcomes(result) == [("updated", None)] and (result["counts"]["renamed"], result["counts"]["moved"]) == (1, 1)
    (asset,) = store.saved["assets"].values()
    assert asset["name"] == "renamed" and store.saved["locations"][asset["location_id"]]["name"] == "B12 / F4 / Plant"
    assert store.saved["audit"][-1][2] == {"source_code": "src", "test_data": False, "created": 0, "renamed": 1, "moved": 1}


def test_a_changed_category_is_reported_not_applied(store):
    sync(store, [device()])
    result = sync(store, [device(category="CCTV")])
    assert outcomes(result) == [("unchanged", "category_changed")] and result["counts"]["category_changed"] == 1
    assert store.saved["assets"][1]["category"] == "HVAC" and len(store.saved["audit"]) == 1


def test_test_data_is_marked_as_test(store):
    sync(store, [device()], test_data=True)
    assert [m["origin"] for m in store.saved["mappings"].values()] == ["discovery_test"] and store.saved["audit"][0][2]["test_data"] is True
