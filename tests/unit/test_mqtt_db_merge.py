"""Stage 4 (mqtt-db-discovery/design.md): an MQTT, a database and a labelled REST source in one building, through the real runtime
walk, Core's snapshot validator, Discovery and the merged tree. Fakes only: in-process broker, fake database, local reference server."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.ingestion.impl import inventory as core  # noqa: E402
from connectors.mqtt.registration import registration as mqtt_registration  # noqa: E402
from connectors.mqtt.simulator import MqttSimulator  # noqa: E402
from connectors.postgres.registration import registration as postgres_registration  # noqa: E402
from connectors.reference_rest.registration import registration as rest_registration  # noqa: E402
from connectors.runtime.config import InMemorySecretStore, InstanceConfig  # noqa: E402
from connectors.runtime.discovery import Discoverer  # noqa: E402
from connectors.runtime.lifecycle import Instance  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import MemoryStore  # noqa: E402
from test_mqtt_discovery import BASE, LAYOUT, PW  # noqa: E402
from test_postgres_adapter import SETTINGS, FakeDb as FakeClientDb, node  # noqa: E402
from test_reference_rest_inventory import TOKEN, url  # noqa: E402,F401  (url: the reference server fixture)

TOPICS = ["site/12/3/Server Room/BMS/ahu1/temp", "site/12/4/r1/Lighting/dim1/level"]
DB_NODES = [node("b", role="building", name="Tower HQ", number="12"), node("f3", "b", "floor", "Third floor", number=3),
            node("f4", "b", "floor", "Fourth floor", number=4), node("srv", "f3", "room", " server room "),
            node("door", "srv", "device", "Door 1", "Access control")]


def snapshot_of(registration, source_code, settings, secret):
    """One real runtime walk, then Core's strict receipt check of the body as it travels."""
    name = next(iter(secret))
    instance = Instance(InstanceConfig(source_code, registration.adapter_id, settings, {name: "k"}, source_code=source_code,
                                       simulator=True), registration, InMemorySecretStore({"k": secret[name]}))
    instance.start()
    return core.validate_snapshot(json.loads(json.dumps(Discoverer(600).discover(instance))), source_code=source_code)


def rows(snapshot):
    """What ``db.inventory_nodes`` returns for a stored snapshot; no device has a Core mapping yet."""
    return [{**a, "point_count": sum(p["asset_external_id"] == a["external_id"] for p in snapshot.points), "unmapped": True}
            for a in snapshot.assets]


def test_three_kinds_of_source_give_one_floor_per_client_number(url, monkeypatch):  # noqa: F811
    broker = MqttSimulator(retained=dict.fromkeys(TOPICS, b"1")).start()
    try:
        snapshots = [
            snapshot_of(mqtt_registration(), "mqtt-bus",
                        {**BASE, "broker": broker.address, "discover_seconds": 1,
                         "topic_layout": LAYOUT.replace("site/", "site/{building_number}/")}, {"password": PW}),
            snapshot_of(postgres_registration(FakeClientDb(nodes=DB_NODES, points=[]).connect), "client-db", dict(SETTINGS),
                        {"password": "db-pass"}),
            snapshot_of(rest_registration(), "ref-bms", {"base_url": url}, {"token": TOKEN})]
    finally:
        broker.stop()
    assert [s.complete for s in snapshots] == [False, True, True]           # a quiet topic cannot be seen
    ids = {s.source_code: i for i, s in enumerate(snapshots, 1)}
    MemoryStore(sources=ids, snapshots={ids[s.source_code]: ({"snapshot_pk": 1, "complete": s.complete}, rows(s))
                                        for s in snapshots}).apply(monkeypatch)
    box = api.discovery_box(FakeDb(), accept_test_data=True)
    for s in snapshots:
        box.run_discovery_from_inventory(s.source_code, evidence_origin=s.evidence_origin)

    tree = box.site_tree(sorted(ids))

    (building,) = tree["buildings"]
    assert building["number"] == "12" and building["names"] == ["12", "Tower", "Tower HQ"]
    assert [(f["number"], f["names"], sorted(i["source_code"] for i in f["items"])) for f in building["floors"]] == [
        ("3", ["3", "Level 3", "Third floor"], ["client-db", "mqtt-bus", "ref-bms"]),
        ("4", ["4", "Fourth floor"], ["client-db", "mqtt-bus"])]
    third, fourth = building["floors"]
    (room,) = third["rooms"]                                                # equal names, whatever the case and outer spaces
    assert sorted(i["source_code"] for i in room["items"]) == ["client-db", "mqtt-bus", "ref-bms"]
    assert {s["name"]: [(d["source_code"], d["name"]) for d in s["devices"]] for s in room["systems"]} == {
        "Access control": [("client-db", "Door 1")], "BMS": [("mqtt-bus", "ahu1"), ("ref-bms", "T-301")],
        "Fire alarm": [("ref-bms", "SD-301")]}
    assert [(r["name"], [s["name"] for s in r["systems"]]) for r in fourth["rooms"]] == [("r1", ["Lighting"])]
    # only what the reference source itself leaves out: nothing of the other two is left over
    assert [(n["source_code"], n["external_id"], n["reason"]) for n in tree["needs_placing"]] == [("ref-bms", "bms-spare", "no_floor")]
    assert [(n["source_code"], n["external_id"]) for n in tree["unlabelled"]] == [("ref-bms", "bms-misc")]
    assert tree["test_data"] is True
