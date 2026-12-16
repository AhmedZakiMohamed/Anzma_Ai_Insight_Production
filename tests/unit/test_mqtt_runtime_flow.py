"""Phase 6 complete flow, offline: MQTT broker simulator -> MQTT adapter -> universal runtime -> engine -> Core sink -> (fake) Core.

Site Mappings are SYNTHETIC TEST DATA in a temp directory with a digest-matching review block (as the EBO and BACnet tests do). They approve
nothing real; the real approver is the owner alone. Simulator evidence only: no real broker, no real Core.
"""
import json
from datetime import timedelta

import pytest

from connectors.engine import mapping as engine_mapping
from connectors.mqtt import codec
from connectors.mqtt.registration import registration as mqtt_registration
from connectors.mqtt.simulator import MqttSimulator
from connectors.runtime import (ConfigurationError, ConnectorRegistry, HttpCoreSink, InMemorySecretStore, InstanceConfig, RuntimeEngine)
from connectors.sdk.conformance import check_ingest_batch
from tests.fixtures.runtime_stubs import T0
from tests.unit.test_runtime_integration_offline import CORE_KEY, FakeCore, serve

QUALITY = {"ok": "GOOD", "stale": "UNCERTAIN", "fault": "BAD"}
PW_A, PW_B = "pw-a-111111", "pw-b-222222"


def payload(value, ts="2026-12-14T11:59:30Z", state="ok"):
    return json.dumps({k: v for k, v in {"value": value, "timestamp": ts, "state": state}.items() if v is not None}).encode()


def point(topic, asset, metric, unit, conversion):
    return {"point_external_id": "mqtt:" + topic, "asset_external_id": asset, "metric_code": metric, "source_unit": unit,
            "conversion": conversion, "quality_rules": QUALITY}


def mapping_doc(source_code, points, approved=True, **extra):
    doc = {"format": "mqtt-site-mapping/1", "source_code": source_code, "building_code": "MAIN-TOWER", "origin": "lab_restored_backup",
           "inventory_snapshot_ref": "sha256:" + "ab" * 32, "points": points, "alarm_sources": [], **extra}
    doc["review"] = {"status": "draft"}
    if approved:
        doc["review"] = {"status": "approved", "approved_by": engine_mapping.APPROVER, "approved_at": "2026-12-14T09:00:00Z",
                         "approved_digest": engine_mapping.compute_digest(doc)}
    return doc


AHU = [point("site/ahu1/temp", "ahu-1", "temperature", "C", "identity_C"),
       point("site/ahu1/ret", "ahu-1-return", "temperature", "degF", "degF_to_C"),
       point("site/ahu1/fan", "ahu-1-fan", "power_kw", "W", "W_to_kW"),
       point("site/ahu1/fault", "ahu-1-faulty", "temperature", "C", "identity_C"),
       point("site/ahu1/silent", "ahu-1-silent", "temperature", "C", "identity_C"),
       point("site/ahu1/notime", "ahu-1-notime", "temperature", "C", "identity_C"),
       point("site/ahu1/nostate", "ahu-1-nostate", "temperature", "C", "identity_C"),
       point("site/ahu1/text", "ahu-1-text", "temperature", "C", "identity_C")]
RETAINED = {"site/ahu1/temp": payload(21.5), "site/ahu1/ret": payload(70.0), "site/ahu1/fan": payload(1500),
            "site/ahu1/fault": payload(19.0, state="fault"), "site/ahu1/notime": payload(20.0, ts=None),
            "site/ahu1/nostate": payload(20.0, state=None), "site/ahu1/text": payload("warm")}


@pytest.fixture
def world(tmp_path):
    FakeCore.batches, FakeCore.mode, FakeCore.auth = [], "ok", []
    sim = MqttSimulator(retained=dict(RETAINED), password=PW_A).start()
    sim2 = MqttSimulator(retained={"b/t": payload(5.0)}, password=PW_B).start()
    core, core_url = serve(FakeCore)
    registry = ConnectorRegistry()
    registry.register(mqtt_registration())
    secrets = InMemorySecretStore({"mqtt/a": PW_A, "mqtt/b": PW_B})
    engine = RuntimeEngine(registry, secrets, HttpCoreSink(core_url, CORE_KEY), clock=lambda: T0)

    def write(name, doc):
        path = tmp_path / name
        path.write_text(json.dumps(doc))
        return str(path)

    def add(instance_id, broker, ref="mqtt/a", mapping_path=None, interval=60.0, **extra):
        settings = {"broker": broker.address, "username": "anzma", "tls": False, "allow_cleartext": True, "listen_seconds": 1.0, "timeout_seconds": 1.0, **extra}
        if mapping_path:
            settings["mapping_path"] = mapping_path
        return engine.add_instance(InstanceConfig(instance_id, "anzma.mqtt", settings, {"password": ref}, interval))
    engine.sim, engine.sim2, engine.write, engine.add = sim, sim2, write, add
    yield engine
    engine.shutdown()
    core.shutdown()
    core.server_close()
    sim.stop()
    sim2.stop()


def run(engine, now):
    return [f.result(timeout=20) for f in engine.tick(now)]


def by_asset(batches):
    return {r["asset"]["external_id"]: r for b in batches for r in b["records"]}


def test_polled_mqtt_telemetry_reaches_core_through_the_shared_pipeline(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU)))
    world.start("mq-ahu")
    assert world.status("mq-ahu")["mode"] == "sync"
    result = run(world, T0)[0]
    assert result["ok"] is True and result["complete"] is False
    batch = FakeCore.batches[0]
    assert batch["contract_version"] == "1.0" and batch["delivery_mode"] == "LIVE" and batch["source"]["connector"] == {"name": "anzma.mqtt", "version": "0.1.0"}
    assert check_ingest_batch(batch) == [] and set(FakeCore.auth) == {"Bearer " + CORE_KEY}
    got = by_asset(FakeCore.batches)
    assert got["ahu-1"]["value"] == 21.5 and got["ahu-1"]["quality"] == "GOOD" and got["ahu-1"]["unit"] == "C"
    assert got["ahu-1-return"]["value"] == pytest.approx((70.0 - 32) * 5 / 9) and got["ahu-1-fan"]["value"] == 1.5
    assert got["ahu-1-faulty"]["quality"] == "BAD"
    assert all(r["observed_at"] == "2026-12-14T11:59:30Z" for r in got.values())            # the PUBLISHER's timestamp
    assert set(got) == {"ahu-1", "ahu-1-return", "ahu-1-fan", "ahu-1-faulty"}               # silent / no time / no state / text: not sent
    assert got["ahu-1"]["source_metadata"]["point_id"] == "mqtt:site/ahu1/temp" and "retrieved_at" in got["ahu-1"]["source_metadata"]


def test_the_outcome_names_every_drop_reason(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU)))
    world.start("mq-ahu")
    detail = run(world, T0)[0]["detail"]
    assert "read=7" in detail and "mapped=4" in detail
    for reason in ("'no_message': 1", "'timestamp_unavailable': 1", "'quality_unmapped': 1", "'value_not_numeric': 1"):
        assert reason in detail
    assert world.status("mq-ahu")["last_complete"] is False and world.status("mq-ahu")["last_error"] is None


def test_a_wholly_silent_broker_is_a_retryable_timeout_not_empty_success(world):
    world.sim.retained.clear()
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU)), listen_seconds=0.3)
    world.start("mq-ahu")
    assert run(world, T0)[0]["ok"] is False
    s = world.status("mq-ahu")
    assert s["last_error"]["category"] == "TIMEOUT" and s["state"] == "RUNNING" and FakeCore.batches == []


def test_wrong_password_opens_the_circuit_at_once_and_never_leaks_the_secret(world):
    world.add("mq-ahu", world.sim, ref="mqtt/b", mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU)))
    with pytest.raises(ConnectionError):                                       # the start-up connection test already fails
        world.start("mq-ahu")
    s = world.status("mq-ahu")
    assert s["state"] == "FAILED" and s["last_error"]["category"] == "AUTHENTICATION"
    assert run(world, T0) == [] and world.sim.received_types.count(codec.CONNECT) == 1       # circuit open: nothing is retried
    assert PW_A not in json.dumps(world.statuses()) and PW_B not in json.dumps(world.statuses())


def test_credentials_are_isolated_per_instance(world):
    world.add("mq-a", world.sim, ref="mqtt/a", mapping_path=world.write("a.json", mapping_doc("mq-a", AHU[:1])))
    world.add("mq-b", world.sim2, ref="mqtt/b", mapping_path=world.write("b.json", mapping_doc("mq-b", [point("b/t", "b-1", "temperature", "C", "identity_C")])))
    world.add("mq-cross", world.sim2, ref="mqtt/a", mapping_path=world.write("c.json", mapping_doc("mq-cross", [point("b/t", "b-2", "temperature", "C", "identity_C")])))
    world.start("mq-a"), world.start("mq-b")
    with pytest.raises(ConnectionError):
        world.start("mq-cross")
    run(world, T0)
    assert world.status("mq-a")["state"] == "RUNNING" and world.status("mq-b")["state"] == "RUNNING"
    assert world.status("mq-cross")["state"] == "FAILED"                     # instance A's secret does not open broker B
    assert {b["source"]["source_code"] for b in FakeCore.batches} == {"mq-a", "mq-b"}
    assert set(world.sim.seen_credentials) == {("anzma", PW_A)}            # broker A only ever saw its own password
    assert set(world.sim2.seen_credentials) == {("anzma", PW_A), ("anzma", PW_B)} and ("anzma", PW_A) not in FakeCore.auth


def test_core_unavailable_is_retried_and_recovers_on_the_next_poll(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU[:1])))
    world.start("mq-ahu")
    FakeCore.mode = "down"
    assert run(world, T0)[0]["ok"] is False
    assert world.status("mq-ahu")["state"] == "RUNNING" and world.status("mq-ahu")["consecutive_failures"] == 1
    FakeCore.mode = "ok"
    assert run(world, T0 + timedelta(seconds=120))[0]["ok"] is True
    assert world.status("mq-ahu")["consecutive_failures"] == 0 and len(FakeCore.batches) == 1


def test_core_rejecting_records_stops_the_instance(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU[:1])))
    world.start("mq-ahu")
    FakeCore.mode = "reject"
    run(world, T0)
    assert world.status("mq-ahu")["state"] == "FAILED" and world.status("mq-ahu")["last_error"]["category"] == "CORE_REJECTED"


def test_broker_outage_then_restart_recovers_with_the_same_runtime(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU[:1])))
    world.start("mq-ahu")
    world.sim.silent = True
    assert run(world, T0)[0]["ok"] is False
    world.sim.silent = False
    assert run(world, T0 + timedelta(seconds=120))[0]["ok"] is True


def test_an_unapproved_or_altered_mapping_cannot_start_a_sync_instance(world):
    stale = mapping_doc("mq-ahu", AHU[:1])
    stale["points"][0]["quality_rules"]["extra"] = "GOOD"
    for name, doc in (("draft", mapping_doc("mq-ahu", AHU[:1], approved=False)), ("stale", stale)):
        world.add("i-" + name, world.sim, mapping_path=world.write(name + ".json", doc))
        with pytest.raises(ConfigurationError):
            world.start("i-" + name)
    assert FakeCore.batches == []


def test_mapping_with_alarm_sources_wildcard_ids_or_wrong_format_is_refused(world):
    alarm = mapping_doc("x", AHU[:1], alarm_sources=[{"alarm_source_id": "x", "asset_external_id": "a",
                                                      "transition_map": {"raised": "door_opened"}, "severity_map": {"high": "WARNING"}}])
    wrong = mapping_doc("x", AHU[:1])
    wrong["format"] = "bacnet-ip-site-mapping/1"
    wild = mapping_doc("x", [point("site/ahu1/#", "a", "temperature", "C", "identity_C")])
    for name, doc in (("alarm", alarm), ("wrong", wrong)):
        world.add("i-" + name, world.sim, mapping_path=world.write(name + ".json", doc))
        with pytest.raises(ConfigurationError):
            world.start("i-" + name)
    for i, bad in enumerate(("site/ahu1/#", "site/+/temp", "#", "", "a" * 300)):          # wildcard, wildcard-only, empty, too long
        doc = mapping_doc("x", [point(bad, "a", "temperature", "C", "identity_C")])
        world.add(f"i-bad{i}", world.sim, mapping_path=world.write(f"bad{i}.json", doc))
        with pytest.raises(ConfigurationError):                                       # never starts, so it can never report polling success
            world.start(f"i-bad{i}")
        assert world.status(f"i-bad{i}")["state"] == "FAILED"
    assert FakeCore.batches == []


def test_settings_validation(world):
    ok = {"broker": "10.0.0.1", "username": "u"}
    for settings, refs in ((ok, {}), ({**ok, "password": "x"}, {"password": "r"}), ({**ok, "surprise": 1}, {"password": "r"}),
                           ({"broker": "10.0.0.1"}, {"password": "r"}), ({**ok, "listen_seconds": 0}, {"password": "r"}),
                           ({**ok, "tls": "maybe"}, {"password": "r"}), ({**ok}, {"password": "bad ref"}), ({**ok}, {"token": "r"})):
        with pytest.raises(ConfigurationError):
            world.add_instance(InstanceConfig("bad", "anzma.mqtt", settings, refs))


def test_only_subscriber_packets_were_sent_to_the_broker(world):
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", mapping_doc("mq-ahu", AHU)))
    world.start("mq-ahu")
    run(world, T0)
    world.stop("mq-ahu")
    assert set(world.sim.received_types) <= {codec.CONNECT, codec.SUBSCRIBE, codec.DISCONNECT}


def test_monitor_only_instance_and_two_adapters_share_one_runtime(world):
    from connectors.bacnet_ip.registration import registration as bacnet
    world.registry.register(bacnet())
    world.add("mq-watch", world.sim)
    world.start("mq-watch")
    assert world.status("mq-watch")["mode"] == "health" and run(world, T0)[0]["ok"] is True and FakeCore.batches == []
    assert world.registry.adapter_ids() == ("anzma.bacnet-ip", "anzma.mqtt")


def test_a_retained_poison_message_cannot_stop_the_instance_or_block_healthy_topics(world):
    """Regression for the 400-digit OverflowError: the bad message is dropped and counted; healthy records are delivered every poll."""
    world.sim.retained["site/ahu1/poison"] = b'{"value": 1' + b"0" * 400 + b', "timestamp": "2026-12-14T11:59:30Z", "state": "ok"}'
    world.sim.retained["site/ahu1/inf"] = b'{"value": 1e999, "timestamp": "2026-12-14T11:59:30Z", "state": "ok"}'
    doc = mapping_doc("mq-ahu", AHU[:1] + [point("site/ahu1/poison", "ahu-p", "temperature", "C", "identity_C"),
                                          point("site/ahu1/inf", "ahu-i", "temperature", "C", "identity_C")])
    world.add("mq-ahu", world.sim, mapping_path=world.write("ahu.json", doc))
    world.start("mq-ahu")
    for n in range(3):                                                           # the retained message returns on every poll
        result = run(world, T0 + timedelta(seconds=60 * n))[0]
        assert result["ok"] is True and result["complete"] is False and "'value_out_of_range': 2" in result["detail"]
        assert world.status("mq-ahu")["state"] == "RUNNING" and world.status("mq-ahu")["last_error"] is None
    assert len(FakeCore.batches) == 3 and all(set(by_asset([b])) == {"ahu-1"} for b in FakeCore.batches)


def _poll_both_at_once(world, ids, window=1.5):
    for i in ids:
        world.start(i)
    futures = world.tick(T0)
    assert len(futures) == len(ids)
    return [f.result(timeout=20) for f in futures]


def test_two_instances_with_identical_settings_get_different_client_ids_and_never_take_each_other_over(world):
    """The limitation the review found: same broker, same user, same mapping file. The runtime now supplies each instance's own id."""
    path = world.write("shared.json", mapping_doc("mq-shared", AHU[:1] + [point("site/ahu1/silent", "ahu-s", "temperature", "C", "identity_C")]))
    for name in ("twin-a", "twin-b"):
        world.add(name, world.sim, mapping_path=path, listen_seconds=1.5)          # identical in every setting; only the instance id differs
    results = _poll_both_at_once(world, ("twin-a", "twin-b"))
    assert all(r["ok"] is True for r in results)
    assert world.sim.takeovers == []
    poll_ids = {cid for cid in world.sim.seen_client_ids if cid.endswith("-p")}
    assert len(poll_ids) == 2                                                       # two distinct poll sessions, concurrently open


def test_the_client_id_is_stable_across_a_restart_and_differs_per_instance_id(world):
    path = world.write("one.json", mapping_doc("mq-one", AHU[:1]))
    world.add("plant-a", world.sim, mapping_path=path)
    world.add("plant-b", world.sim, mapping_path=path)
    world.start("plant-a"), world.start("plant-b")
    run(world, T0)
    world.stop("plant-a"), world.reset("plant-a")
    world.start("plant-a")                                                          # rebuilt connector, same instance id
    run(world, T0 + timedelta(seconds=120))
    from connectors.mqtt.config import derive_client_id
    host, port = world.sim.address.split(":")
    expect_a = derive_client_id("plant-a", host, int(port), "anzma") + "-p"
    expect_b = derive_client_id("plant-b", host, int(port), "anzma") + "-p"
    assert expect_a != expect_b and expect_a in world.sim.seen_client_ids and expect_b in world.sim.seen_client_ids
    assert world.sim.seen_client_ids.count(expect_a) >= 2                            # the same id again after the rebuild
    assert world.sim.takeovers == []


def test_an_explicit_client_id_setting_still_overrides_the_derived_one(world):
    world.add("plant-a", world.sim, mapping_path=world.write("o.json", mapping_doc("mq-o", AHU[:1])), client_id="fixed-id")
    world.start("plant-a")
    run(world, T0)
    assert {cid for cid in world.sim.seen_client_ids} == {"fixed-id-h", "fixed-id-p"}
