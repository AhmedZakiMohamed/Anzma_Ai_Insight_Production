"""Phase 5 complete flow, offline: BACnet simulator -> BACnet adapter -> universal runtime -> engine -> Core sink -> (fake) Core.

The Site Mappings here are SYNTHETIC TEST DATA written to a temp directory and given a digest-matching review block, exactly like the
EBO tests do. They approve nothing real; the real approver is the owner alone.
"""
import json
from datetime import timedelta

import pytest

from connectors.bacnet_ip import constants as k
from connectors.bacnet_ip.registration import registration as bacnet_registration
from connectors.bacnet_ip.simulator import BacnetSimulator, standard_site
from connectors.engine import mapping as engine_mapping
from connectors.reference_rest.registration import registration as rest_registration
from connectors.runtime import (ConfigurationError, ConnectorRegistry, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine)
from connectors.sdk.conformance import check_ingest_batch
from tests.fixtures.runtime_stubs import T0
from tests.unit.test_runtime_integration_offline import CORE_KEY, FakeCore, serve

QUALITY = {"normal": "GOOD", "in_alarm": "GOOD", "overridden": "UNCERTAIN", "fault+reliability_over_range": "BAD"}


def point(pid, asset, metric, unit, conversion):
    return {"point_external_id": pid, "asset_external_id": asset, "metric_code": metric, "source_unit": unit,
            "conversion": conversion, "quality_rules": QUALITY}


def mapping_doc(source_code, points, approved=True, **extra):
    doc = {"format": "bacnet-ip-site-mapping/1", "source_code": source_code, "building_code": "MAIN-TOWER", "origin": "lab_restored_backup",
           "inventory_snapshot_ref": "sha256:" + "ab" * 32, "points": points, "alarm_sources": [], **extra}
    doc["review"] = {"status": "draft"}
    if approved:
        doc["review"] = {"status": "approved", "approved_by": engine_mapping.APPROVER, "approved_at": "2026-12-14T09:00:00Z",
                         "approved_digest": engine_mapping.compute_digest(doc)}
    return doc


AHU = [point("bacnet:1001/analog-input/1", "ahu-1", "temperature", "C", "identity_C"),
       point("bacnet:1001/analog-input/2", "ahu-1-return", "temperature", "degF", "degF_to_C"),
       point("bacnet:1001/analog-value/1", "ahu-1-fan", "power_kw", "W", "W_to_kW"),
       point("bacnet:1001/analog-input/3", "ahu-1-room", "humidity", "%", "identity_percent"),
       point("bacnet:1001/analog-input/4", "ahu-1-faulty", "temperature", "C", "identity_C"),
       point("bacnet:1001/analog-input/5", "ahu-1-over", "temperature", "C", "identity_C"),
       point("bacnet:1001/analog-input/6", "ahu-1-noflags", "temperature", "C", "identity_C"),     # no status-flags: dropped
       point("bacnet:1001/analog-input/8", "ahu-1-nan", "temperature", "C", "identity_C"),          # NaN: dropped
       point("bacnet:1001/binary-input/1", "ahu-1-fan-status", "cpu_load", "%", "identity_percent")]  # unit/metric reuse for a numeric 1
CHILLER = [point("bacnet:2002/analog-input/1", "chiller-1", "temperature", "C", "identity_C"),
           point("bacnet:2002/analog-input/2", "chiller-1-return", "temperature", "K", "K_to_C"),
           point("bacnet:3003/analog-input/1", "meter-3", "power_kw", "kW", "identity_kW")]         # device with no clock: dropped


@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    sim = BacnetSimulator(standard_site()).start()
    core, core_url = serve(FakeCore)
    registry = ConnectorRegistry()
    registry.register(bacnet_registration())
    engine = RuntimeEngine(registry, InMemorySecretStore(), HttpCoreSink(core_url, CORE_KEY), clock=lambda: T0)

    def write(name, doc):
        path = tmp_path / name
        path.write_text(json.dumps(doc))
        return str(path)

    def add(instance_id, devices, mapping_path=None, interval=60.0, **extra):
        settings = {"device_addresses": ",".join(sim.address_of(d) for d in devices), "timeout_seconds": 0.4, "retries": 0, **extra}
        if mapping_path:
            settings["mapping_path"] = mapping_path
        return engine.add_instance(InstanceConfig(instance_id, "anzma.bacnet-ip", settings, {}, interval))
    engine.sim, engine.write, engine.add = sim, write, add
    yield engine
    engine.shutdown()
    core.shutdown()
    core.server_close()
    sim.stop()


def run(engine, now):
    return [f.result(timeout=20) for f in engine.tick(now)]


def by_asset(batches):
    return {r["asset"]["external_id"]: r for b in batches for r in b["records"]}


def test_polled_bacnet_telemetry_reaches_core_through_the_shared_pipeline(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.start("bac-ahu")
    assert world.status("bac-ahu")["mode"] == "sync"
    result = run(world, T0)[0]
    assert result["ok"] is True and result["complete"] is False                 # three mapped points could not be sent: said, not hidden
    assert len(FakeCore.batches) == 1
    batch = FakeCore.batches[0]
    assert batch["contract_version"] == "1.0" and batch["delivery_mode"] == "LIVE" and batch["building_code"] == "MAIN-TOWER"
    assert batch["source"] == {"source_code": "bac-ahu", "connector": {"name": "anzma.bacnet-ip", "version": "0.1.0"}}
    assert check_ingest_batch(batch) == [] and set(FakeCore.auth) == {"Bearer " + CORE_KEY}
    got = by_asset(FakeCore.batches)
    assert got["ahu-1"]["value"] == 21.5 and got["ahu-1"]["unit"] == "C" and got["ahu-1"]["metric_code"] == "temperature"
    assert got["ahu-1-return"]["value"] == pytest.approx((70.0 - 32) * 5 / 9) and got["ahu-1-return"]["unit"] == "C"
    assert got["ahu-1-fan"]["value"] == 1.5 and got["ahu-1-fan"]["unit"] == "kW"
    assert got["ahu-1-room"]["value"] == 48.0 and got["ahu-1-fan-status"]["value"] == 1.0
    assert all(r["observed_at"] == "2026-12-14T12:00:00Z" for r in got.values())              # the DEVICE clock, in UTC
    assert got["ahu-1"]["quality"] == "GOOD" and got["ahu-1-over"]["quality"] == "UNCERTAIN" and got["ahu-1-faulty"]["quality"] == "BAD"
    assert "ahu-1-noflags" not in got and "ahu-1-nan" not in got                              # unknown quality / not a number: dropped
    meta = got["ahu-1"]["source_metadata"]
    assert meta["point_id"] == "bacnet:1001/analog-input/1" and meta["evidence_origin"] == "lab_restored_backup"
    assert meta["mapping_digest"].startswith("sha256:") and meta["read_kind"] == "current_value" and "retrieved_at" in meta


def test_the_outcome_names_every_drop_reason(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.start("bac-ahu")
    detail = run(world, T0)[0]["detail"]
    assert "read=9" in detail and "mapped=7" in detail
    assert "'quality_unmapped': 1" in detail and "'value_not_numeric': 1" in detail
    assert world.status("bac-ahu")["last_complete"] is False and world.status("bac-ahu")["last_error"] is None


def test_a_device_without_a_clock_is_never_given_a_local_timestamp(world):
    world.add("bac-chiller", [2002, 3003], world.write("c.json", mapping_doc("bac-chiller", CHILLER)))
    world.start("bac-chiller")
    run(world, T0)
    got = by_asset(FakeCore.batches)
    assert set(got) == {"chiller-1", "chiller-1-return"}                    # meter-3 (no device clock) dropped as timestamp_unavailable
    assert got["chiller-1"]["value"] == 7.25 and got["chiller-1-return"]["value"] == pytest.approx(12.0)
    assert got["chiller-1"]["observed_at"] == "2026-12-14T12:00:00Z"        # 07:00 local at offset +300


def test_two_bacnet_instances_run_independently_in_one_runtime(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.add("bac-chiller", [2002, 3003], world.write("c.json", mapping_doc("bac-chiller", CHILLER)), interval=300)
    world.add("bac-watch", [1001, 2002, 3003])                                # a third instance of the same adapter: monitored only
    for i in ("bac-ahu", "bac-chiller", "bac-watch"):
        world.start(i)
    assert len(run(world, T0)) == 3
    assert {b["source"]["source_code"] for b in FakeCore.batches} == {"bac-ahu", "bac-chiller"}
    assert {s["instance_id"]: s["mode"] for s in world.statuses()} == {"bac-ahu": "sync", "bac-chiller": "sync", "bac-watch": "health"}
    run(world, T0 + timedelta(seconds=60))                                    # only the 60 s instance (and the monitor) are due
    assert sum(1 for b in FakeCore.batches if b["source"]["source_code"] == "bac-ahu") == 2
    assert sum(1 for b in FakeCore.batches if b["source"]["source_code"] == "bac-chiller") == 1


def test_a_silent_device_fails_one_instance_with_backoff_and_not_the_other(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.add("bac-chiller", [2002], world.write("c.json", mapping_doc("bac-chiller", CHILLER[:2])))
    world.start("bac-ahu"), world.start("bac-chiller")
    world.sim.devices[2002].mute = True
    results = {f.result(20)["ok"] for f in world.tick(T0)}
    assert results == {True, False}
    s = world.status("bac-chiller")
    assert s["state"] == "RUNNING" and s["last_error"]["category"] == "TIMEOUT" and s["consecutive_failures"] == 1
    assert world.status("bac-ahu")["state"] == "RUNNING" and world.status("bac-ahu")["last_error"] is None
    world.sim.devices[2002].mute = False
    assert run(world, T0 + timedelta(seconds=2))[0]["ok"] is True            # recovered after the backoff
    assert world.status("bac-chiller")["consecutive_failures"] == 0


def test_core_rejecting_records_stops_the_instance(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.start("bac-ahu")
    FakeCore.mode = "reject"
    run(world, T0)
    assert world.status("bac-ahu")["state"] == "FAILED" and world.status("bac-ahu")["last_error"]["category"] == "CORE_REJECTED"


def test_an_unapproved_or_altered_mapping_cannot_start_a_sync_instance(world):
    draft = world.write("draft.json", mapping_doc("bac-ahu", AHU, approved=False))
    stale = mapping_doc("bac-ahu", AHU)
    stale["points"][0]["quality_rules"]["extra"] = "GOOD"                   # changed after approval: the digest no longer matches
    world.add("bac-draft", [1001], draft)
    world.add("bac-stale", [1001], world.write("stale.json", stale))
    for i in ("bac-draft", "bac-stale"):
        with pytest.raises(ConfigurationError):
            world.start(i)
        assert world.status(i)["state"] == "FAILED"
    assert FakeCore.batches == []


def test_a_mapping_with_alarm_sources_or_the_wrong_format_is_refused(world):
    with_alarm = mapping_doc("bac-ahu", AHU, alarm_sources=[{"alarm_source_id": "x", "asset_external_id": "a",
                                                             "transition_map": {"raised": "door_opened"}, "severity_map": {"high": "WARNING"}}])
    wrong = mapping_doc("bac-ahu", AHU)
    wrong["format"] = "ebo-ews-site-mapping/1"
    for name, doc in (("alarm.json", with_alarm), ("wrong.json", wrong)):
        world.add("i-" + name[:-5], [1001], world.write(name, doc))
        with pytest.raises(ConfigurationError):
            world.start("i-" + name[:-5])


def test_settings_validation_rejects_bad_bacnet_settings(world):
    for settings in ({"device_addresses": "224.0.0.1"}, {"device_addresses": ""}, {"device_addresses": "10.0.0.1", "timeout_seconds": 0},
                     {"device_addresses": "10.0.0.1", "password": "x"}, {"device_addresses": "10.0.0.1", "surprise": 1}):
        with pytest.raises(ConfigurationError):
            world.add_instance(InstanceConfig("bad", "anzma.bacnet-ip", settings, {}))
    with pytest.raises(ConfigurationError):                                   # BACnet has no credentials: a secret reference is refused
        world.add_instance(InstanceConfig("bad", "anzma.bacnet-ip", {"device_addresses": "10.0.0.1"}, {"token": "r"}))


def test_the_runtime_sent_only_read_services_to_every_device(world):
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.start("bac-ahu")
    run(world, T0)
    world.stop("bac-ahu")
    assert world.sim.services() == {"who-is", "read-property"}


def test_bacnet_and_reference_rest_share_one_runtime_and_one_sink(world, tmp_path):
    world.registry.register(rest_registration())
    world.add("bac-ahu", [1001], world.write("ahu.json", mapping_doc("bac-ahu", AHU)))
    world.start("bac-ahu")
    run(world, T0)
    assert world.registry.adapter_ids() == ("anzma.bacnet-ip", "anzma.reference-rest")
    assert world.status("bac-ahu")["adapter_id"] == "anzma.bacnet-ip"
