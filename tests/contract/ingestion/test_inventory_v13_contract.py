"""inventory/1.3 (connector labels) between the connector SDK and Core: same hash, same accept/reject; 1.2 is unchanged."""
import json

import pytest

from app.boxes.ingestion.impl import inventory as core
from connectors.sdk import (ExternalPoint, InventorySnapshotV13, InventoryValidationError, LabelledNode, parse_snapshot)

NOW = "2026-12-22T10:00:00+00:00"
NODES = (LabelledNode("B", "site", "Tower", role="building", number="12", holds_points=False),
         LabelledNode("F", "level", "L3", "B", role="floor", number="3", holds_points=False),
         LabelledNode("R", "space", "Server Room", "F", role="room", holds_points=False),
         LabelledNode("D", "stat", "T-1", "R", role="device", system="BMS", category="HVAC", safety=False,
                      vendor="Acme", holds_points=True),
         LabelledNode("X", "folder", "misc", "B", role="other", holds_points=False))


def build(assets=NODES, points=(ExternalPoint("T", "D", "float"),)):
    return InventorySnapshotV13.build(
        snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.0.0", generated_at=NOW,
        complete=True, evidence_origin="lab_restored_backup", scope="local_server", local_coverage="complete",
        site_coverage="not_assessed", assets=assets, points=points)


def wire():
    return json.loads(json.dumps(build().to_mapping()))


def test_core_accepts_what_the_sdk_builds_with_the_same_hash_and_keeps_every_label():
    s, body = build(), wire()
    got = core.validate_snapshot(body, source_code="src")
    assert got.contract_version == "inventory/1.3" and got.content_hash == s.content_hash == core.content_hash(body)
    device = next(a for a in got.assets if a["external_id"] == "D")
    assert (device["role"], device["system"], device["category"], device["safety"], device["vendor"]) == \
        ("device", "BMS", "HVAC", False, "Acme")
    assert parse_snapshot(body).content_hash == s.content_hash


def node(body, i="D"):
    return next(a for a in body["assets"] if a["external_id"] == i)


BAD = {
    "role-missing": lambda m: node(m).pop("role"),
    "role-null": lambda m: node(m).update(role=None),
    "role-unknown": lambda m: node(m).update(role="vendor"),
    "system-empty": lambda m: node(m).update(system="  "),
    "system-too-long": lambda m: node(m).update(system="x" * 129),
    "system-control-char": lambda m: node(m).update(system="BMS\nforged line"),
    "number-not-text": lambda m: node(m, "F").update(number=3),
    "vendor-too-long": lambda m: node(m).update(vendor="x" * 129),
    "category-unknown": lambda m: node(m).update(category="BMS"),
    "safety-not-boolean": lambda m: node(m).update(safety=1),
    "label-changed-after-hashing": lambda m: node(m).update(system="Access control"),
    "unknown-label": lambda m: node(m).update(floor="3"),
    "holds-points-missing": lambda m: node(m).pop("holds_points"),
}


@pytest.mark.parametrize("name", BAD)
def test_sdk_and_core_both_refuse_a_bad_label(name):
    body = wire()
    BAD[name](body)
    with pytest.raises(InventoryValidationError):
        parse_snapshot(body)
    with pytest.raises(core.InventoryRejected):
        core.validate_snapshot(body, source_code="src")


def test_a_1_2_body_may_not_carry_labels():
    body = {**wire(), "contract_version": "inventory/1.2"}
    with pytest.raises(core.InventoryRejected):
        core.validate_snapshot(body, source_code="src")
