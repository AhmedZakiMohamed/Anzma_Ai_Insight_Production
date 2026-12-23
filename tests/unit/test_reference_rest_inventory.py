"""Stage 2: the reference REST source lists a labelled inventory, and a real walk over HTTP is accepted by Core's validator."""
import json
import os
import threading
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import pytest

from app.boxes.ingestion.impl import inventory as core
from connectors.reference_rest import connector as rest, server
from connectors.reference_rest.registration import registration
from connectors.runtime.config import InMemorySecretStore, InstanceConfig
from connectors.runtime.discovery import Discoverer
from connectors.runtime.engine import RuntimeEngine
from connectors.runtime.lifecycle import Instance
from connectors.runtime.registry import ConnectorRegistry

TOKEN = "local-test-secret"


@pytest.fixture
def url(monkeypatch):
    monkeypatch.setenv("REFERENCE_API_TOKEN", TOKEN)
    monkeypatch.delenv("REFERENCE_INVENTORY_FILE", raising=False)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def walk(url):
    """The real runtime walk over the real adapter registration, against the real reference server."""
    instance = Instance(InstanceConfig("ref-1", "anzma.reference-rest", {"base_url": url}, {"token": "k"},
                                       source_code="ref-bms", simulator=True),
                        registration(), InMemorySecretStore({"k": TOKEN}))
    instance.start()
    return core.validate_snapshot(json.loads(json.dumps(Discoverer(600).discover(instance))), source_code="ref-bms")


def test_a_real_walk_sends_a_complete_labelled_tree_marked_as_test_data(url, monkeypatch):
    monkeypatch.setattr(rest, "INVENTORY_PAGE_LIMIT", 3)     # several pages
    got = walk(url)
    assert (got.contract_version, got.complete, got.evidence_origin) == ("inventory/1.3", True, "lab_restored_backup")
    by_id = {a["external_id"]: a for a in got.assets}
    assert (by_id["bms-b1"]["role"], by_id["bms-b1"]["number"]) == ("building", "12")
    assert (by_id["bms-f3"]["role"], by_id["bms-f3"]["number"], by_id["bms-f3"]["parent_external_id"]) == ("floor", "3", "bms-b1")
    stat = by_id["bms-stat"]
    assert (stat["role"], stat["system"], stat["category"], stat["safety"], stat["vendor"], stat["parent_external_id"]) == \
        ("device", "BMS", "HVAC", False, "Acme Controls", "bms-srv")
    assert by_id["bms-smoke"]["safety"] is True
    assert by_id["bms-ahu"]["parent_external_id"] == "bms-f3"           # a device with no room
    assert by_id["bms-spare"]["parent_external_id"] is None             # a device the source cannot place
    assert by_id["bms-misc"]["role"] == "other"


def test_the_second_source_names_the_same_building_floor_and_room(url, monkeypatch):
    monkeypatch.setenv("REFERENCE_INVENTORY_FILE", "inventory_access.json")
    by_id = {a["external_id"]: a for a in walk(url).assets}
    assert (by_id["acc-b"]["number"], by_id["acc-f3"]["number"], by_id["acc-srv"]["name"]) == ("12", "3", "Server Room")
    assert (by_id["acc-reader"]["system"], by_id["acc-reader"]["safety"]) == ("Access control", True)


def test_the_inventory_needs_the_token(url):
    with pytest.raises(rest.ConnectorError):
        rest.ReferenceRESTConnector(url, "wrong-token", retries=0).discover_nodes()


def test_a_server_name_cannot_read_another_file(url, monkeypatch):
    monkeypatch.setenv("REFERENCE_INVENTORY_FILE", "../server.py")
    with pytest.raises(rest.ConnectorError):
        rest.ReferenceRESTConnector(url, TOKEN, retries=0).discover_nodes()


def test_the_data_is_marked_as_test_data_even_when_the_instance_does_not_say_simulator(url):
    """The reference source is always synthetic: the mark must not depend on an operator remembering a line."""
    instance = Instance(InstanceConfig("ref-1", "anzma.reference-rest", {"base_url": url}, {"token": "k"}, source_code="ref-bms"),
                        registration(), InMemorySecretStore({"k": TOKEN}))
    instance.start()
    assert Discoverer(600).discover(instance)["evidence_origin"] == "lab_restored_backup"


SYSTEM_OF = {"door_opened": "ACCESS_CONTROL", "access_granted": "ACCESS_CONTROL", "camera_offline": "CCTV", "camera_online": "CCTV",
             "link_down": "NETWORKING", "link_up": "NETWORKING"}   # Core refuses an event that does not fit the asset's system


def test_one_run_reads_events_and_inventory_that_name_the_same_devices(url, tmp_path):
    """Charts stage 1, default lookback: every event names a listed device of a system that accepts it."""
    sent = []

    class Core:
        def submit(self, batch):
            sent.extend(batch["records"])
            return {"status": "ACCEPTED", "counts": {"rejected": 0}}

    engine = RuntimeEngine(ConnectorRegistry(), InMemorySecretStore({"k": TOKEN}), Core(),
                           clock=lambda: datetime(2026, 12, 23, tzinfo=timezone.utc))
    engine.registry.register(registration())
    engine.add_instance(InstanceConfig("ref-1", "anzma.reference-rest", {"base_url": url, "source_code": "ref-bms",
                        "building_code": "MAIN-TOWER", "state_path": str(tmp_path / "ref.sqlite3")}, {"token": "k"}, 3600.0))
    try:
        engine.start("ref-1")
        assert [f.result(timeout=20)["ok"] for f in engine.tick()] == [True]
    finally:
        engine.shutdown()
    devices = {a["external_id"]: a for a in walk(url).assets if a["role"] == "device"}
    assert {r["asset"]["external_id"] for r in sent} == {"door-north-01", "door-south-01", "ahu-03", "camera-02", "switch-02"}
    for r in sent:
        device = devices[r["asset"]["external_id"]]
        assert device["category"] == SYSTEM_OF.get(r["event_type"].lower(), device["category"]) and device["category"]
