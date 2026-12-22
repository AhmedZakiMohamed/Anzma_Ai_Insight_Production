"""inventory/1.1 contract between the connector SDK (producer) and Core (receiver). Core must not import ``connectors``;
this test (which may) proves both sides agree on the hash and on accept/reject for shared vectors."""
import inspect
import json

import pytest

from app.boxes.ingestion import api
from app.boxes.ingestion.impl import inventory as core
from connectors.sdk import (BlockingIssue, ExternalAsset, ExternalPoint, InventorySnapshot, InventorySnapshotV11,
                            InventoryValidationError, upgrade_to_1_1)

NOW = "2026-12-14T10:00:00+00:00"
SUB = BlockingIssue("unavailable_reference", "subordinate_server_unavailable", 68)
HIST = BlockingIssue("error_code", "INVALID_REFERENCE", 24)
ASSETS = (ExternalAsset("A1", "device", "AHU", None, "L1", {"floor": 1}), ExternalAsset("A2", "device", "VAV", "A1"),
          ExternalAsset("é-ü", "device", "ünï", "A1"))
POINTS = (ExternalPoint("P1", "A1", "float", "Temp", "degC", {"k": [1, 2]}), ExternalPoint("P2", "A2", "boolean"))


def build(**kw):
    base = dict(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.0.0", generated_at=NOW,
                complete=True, evidence_origin="lab_restored_backup", scope="local_server", local_coverage="complete",
                site_coverage="not_assessed", assets=ASSETS, points=POINTS)
    return InventorySnapshotV11.build(**{**base, **kw})


VALID = {
    "complete-local": build(),
    "with-digest": build(evidence_digest="sha256:" + "ef" * 32, evidence_origin="live_customer_site"),
    "68-unavailable": build(complete=False, blocking_issues=(SUB,), local_coverage="incomplete", site_coverage="incomplete"),
    "68-and-24": build(complete=False, blocking_issues=(SUB, HIST), local_coverage="incomplete", site_coverage="incomplete"),
    "local-complete-with-subordinates": build(complete=False, blocking_issues=(SUB,), local_coverage="complete",
                                              site_coverage="incomplete"),
    "site-wide": build(scope="site_wide", site_coverage="complete"),
    "empty": build(assets=(), points=()),
}


@pytest.mark.parametrize("name", VALID)
def test_core_accepts_what_the_sdk_builds_with_the_same_hash(name):
    s = VALID[name]
    wire = json.loads(json.dumps(s.to_mapping()))          # exactly what travels over HTTP
    got = core.validate_snapshot(wire, source_code="src")
    assert got.content_hash == s.content_hash == core.content_hash(wire)
    assert (got.scope, got.evidence_origin, got.local_coverage, got.site_coverage, got.complete) == (
        s.scope, s.evidence_origin, s.coverage["local"], s.coverage["site"], s.complete)
    assert [(k, c, n) for k, c, n in got.issues] == [(i.kind, i.code, i.count) for i in s.blocking_issues]


MUTATIONS = {
    "origin-relabelled": lambda m: m.update(evidence_origin="live_customer_site"),
    "coverage-changed": lambda m: m.update(coverage={"local": "complete", "site": "incomplete"}),
    "scope-changed": lambda m: m.update(scope="site_wide"),
    "digest-added": lambda m: m.update(evidence_digest="sha256:" + "00" * 32),
    "complete-flipped": lambda m: m.update(complete=not m["complete"]),
    "asset-renamed": lambda m: m["assets"][0].update(name="other"),
    "issue-count": lambda m: m.update(blocking_issues=[{**i, "count": i["count"] + 1} for i in m["blocking_issues"]]),
    "extra-field": lambda m: m.update(extra=1),
    "missing-origin": lambda m: m.pop("evidence_origin"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_sdk_and_core_both_reject_the_same_mutations(name):
    wire = json.loads(json.dumps(VALID["68-and-24"].to_mapping()))
    MUTATIONS[name](wire)
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV11.from_mapping(wire)
    with pytest.raises(core.InventoryRejected):
        core.validate_snapshot(wire, source_code="src")


def test_1_0_is_still_valid_in_the_sdk_and_core_asks_for_the_origin():
    old = InventorySnapshot.build(snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
                                  generated_at=NOW, complete=True, assets=(ExternalAsset("A1", "device"),))
    wire = json.loads(json.dumps(old.to_mapping()))
    assert InventorySnapshot.from_mapping(wire) == old
    with pytest.raises(core.InventoryRejected) as e:
        core.validate_snapshot(wire, source_code="src")
    assert e.value.code == "ORIGIN_REQUIRED"
    up = json.loads(json.dumps(upgrade_to_1_1(old, evidence_origin="lab_restored_backup").to_mapping()))
    assert core.validate_snapshot(up, source_code="src").evidence_origin == "lab_restored_backup"


def test_core_vocabulary_equals_the_sdk_vocabulary():
    from connectors.sdk import inventory_v11 as sdk
    assert (core.EVIDENCE_ORIGINS, core.SCOPES, core.LOCAL_COVERAGE, core.SITE_COVERAGE, core.SUBORDINATE_UNAVAILABLE,
            core.CONTRACT_VERSION, core.FORBIDDEN_METADATA_KEYS) == (
        sdk.EVIDENCE_ORIGINS, sdk.SCOPES, sdk.LOCAL_COVERAGE, sdk.SITE_COVERAGE, sdk.SUBORDINATE_UNAVAILABLE,
        sdk.CONTRACT_VERSION, __import__("connectors.sdk.inventory", fromlist=["x"]).FORBIDDEN_METADATA_KEYS)


def test_ingestion_box_inventory_methods_are_part_of_the_contract():
    assert api.CONTRACT_VERSION == "1.6.0"
    assert list(inspect.signature(api.IngestAPI.submit_inventory_snapshot).parameters) == ["self", "authorization", "body"]
    assert list(inspect.signature(api.IngestAPI.inventory_state).parameters) == ["self", "authorization"]
    assert {"result", "replay"} == set(api.InventoryOutcome.__dataclass_fields__)


def test_uppercase_core_source_codes_agree_on_both_sides():
    s = build(source_code="EBO-P5000")
    wire = json.loads(json.dumps(s.to_mapping()))
    assert core.validate_snapshot(wire, source_code="EBO-P5000").content_hash == s.content_hash
