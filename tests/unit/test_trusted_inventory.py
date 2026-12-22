"""Trusted inventory store (step 2b.8): same validator and write path as the HTTP submit, kept off IngestAPI and the routers, with the
four Discovery-side checks run before it. Fakes only, no database."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.impl.trusted import store_checked
from app.boxes.ingestion import api as ingestion_api
from app.boxes.ingestion.errors import IngestionError
from app.boxes.ingestion.impl import batches, box as box_module, inventory as inv
from tests.unit.test_core_inventory import AUTH, Db, Store, world as http_world  # noqa: F401  (http_world is a fixture)

REPO = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
CONNECTOR = "vendor.conn"


def snap(generated_at="2026-12-20T12:00:00Z", **over):
    b = {"contract_version": "inventory/1.2", "snapshot_id": "t-1", "source_code": "src", "connector_id": CONNECTOR,
         "connector_version": "1.0.0", "generated_at": generated_at, "complete": True, "blocking_issues": [],
         "assets": [{"external_id": "A1", "asset_type": "device", "name": "AHU", "parent_external_id": None, "location": None,
                     "metadata": None, "holds_points": False}],
         "points": [], "evidence_origin": "live_customer_site", "scope": "local_server",
         "coverage": {"local": "complete", "site": "not_assessed"}, "evidence_digest": None, **over}
    b["content_hash"] = inv.content_hash(b)
    return b


@pytest.fixture
def trusted(http_world, monkeypatch):
    store, ingest = http_world
    monkeypatch.setattr(batches, "enabled_source", lambda cur, code: {"source_id": 7, "source_code": code, "status": "ACTIVE"})
    return store, ingest, box_module.TrustedInventoryImpl(Db(store))


class Recorder:
    def __init__(self): self.calls = []
    def store(self, source_code, body): self.calls.append((source_code, body)); return "stored"


def test_trusted_store_uses_the_same_write_path_as_the_http_submit(trusted):
    store, ingest, port = trusted
    out = port.store("src", snap())
    assert not out.replay and out.result["authority"] == "authoritative_local" and store.snapshots[1]["contract_version"] == "inventory/1.2"
    assert ingest.submit_inventory_snapshot(AUTH, snap()).replay and len(store.snapshots) == 1   # HTTP sees the same stored row


def test_trusted_store_rejects_an_invalid_snapshot_with_the_same_validator(trusted):
    store, _, port = trusted
    bad = snap()
    bad["scope"] = "site_wide"                                  # hash no longer matches
    with pytest.raises(IngestionError) as e:
        port.store("src", bad)
    assert e.value.status == 422 and e.value.code == "HASH_MISMATCH" and not store.snapshots
    with pytest.raises(IngestionError) as e:
        port.store("other", snap())                             # body source_code must equal the argument
    assert e.value.code == "SOURCE_MISMATCH"


def test_enabled_source_refuses_unknown_and_disabled_sources():
    class Cur:
        def __init__(self, row): self.row = row
        def execute(self, *a): pass
        def fetchone(self): return self.row
    with pytest.raises(IngestionError) as e:
        batches.enabled_source(Cur(None), "src")
    assert e.value.code == "SOURCE_NOT_FOUND"
    with pytest.raises(IngestionError) as e:
        batches.enabled_source(Cur({"source_id": 1, "source_code": "src", "status": "DISABLED"}), "src")
    assert e.value.code == "SOURCE_DISABLED"


@pytest.mark.parametrize("over", [
    {"scope": "site_wide", "coverage": {"local": "complete", "site": "not_assessed"}},
    {"evidence_origin": "lab_restored_backup"},
    {"connector_id": "other.conn"},
    {"generated_at": "2026-12-20T12:05:01Z"},
])
def test_each_trusted_path_check_rejects_without_storing_or_leaking(over):
    rec = Recorder()
    with pytest.raises(DiscoveryError) as e:
        store_checked(rec, "src", snap(**over), expected_connector_id=CONNECTOR, now=lambda: NOW)
    assert (e.value.status, e.value.code) == (422, "SNAPSHOT_REJECTED") and not rec.calls
    assert "other.conn" not in e.value.message and "AHU" not in e.value.message


def test_a_malformed_body_or_time_is_rejected_and_the_boundary_is_accepted():
    rec = Recorder()
    for bad in ("x", {}, snap(generated_at="not a time"), snap(generated_at="2026-12-20T12:00:00")):
        with pytest.raises(DiscoveryError):
            store_checked(rec, "src", bad, expected_connector_id=CONNECTOR, now=lambda: NOW)
    assert store_checked(rec, "src", snap(generated_at="2026-12-20T12:05:00Z"), expected_connector_id=CONNECTOR, now=lambda: NOW) == "stored"
    assert len(rec.calls) == 1 and rec.calls[0][0] == "src"


def test_the_trusted_port_is_not_on_ingestapi_and_no_router_or_discovery_module_imports_it():
    assert not [n for n in dir(ingestion_api.IngestAPI) if "trusted" in n.lower() or n == "store"]
    names = re.compile(r"trusted_inventory_store|TrustedInventoryStore|TrustedInventoryImpl")
    leaks = [str(p.relative_to(REPO)) for p in (REPO / "app/api").rglob("*.py") if names.search(p.read_text(encoding="utf-8"))]
    assert not leaks
    imports_ingestion = [str(p.relative_to(REPO)) for p in (REPO / "app/boxes/discovery").rglob("*.py")
                         if re.search(r"boxes\.ingestion|boxes import ingestion", p.read_text(encoding="utf-8"))]
    assert not imports_ingestion


def test_the_switch_lets_test_data_in_and_nothing_else():
    from app.boxes.discovery.impl.trusted import store_checked
    rec = Recorder()
    store_checked(rec, "src", snap(evidence_origin="lab_restored_backup"), expected_connector_id=CONNECTOR, accept_test_data=True)
    assert len(rec.calls) == 1
    for bad in (snap(evidence_origin="made_up"), snap(evidence_origin="lab_restored_backup", scope="site_wide")):
        with pytest.raises(DiscoveryError):
            store_checked(rec, "src", bad, expected_connector_id=CONNECTOR, accept_test_data=True)


def test_the_switch_is_off_unless_set_to_exactly_1():
    from app.boxes.config.impl.settings import load_discovery_settings
    assert load_discovery_settings({}).accept_test_data is False
    assert load_discovery_settings({"ANZMA_DISCOVERY_ACCEPT_TEST_DATA": "1"}).accept_test_data is True
    for v in ("0", "true", "yes", " "):
        assert load_discovery_settings({"ANZMA_DISCOVERY_ACCEPT_TEST_DATA": v}).accept_test_data is False
