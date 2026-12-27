"""inventory/1.2 (raw tree) between the connector SDK (producer) and Core (receiver): same hash, same accept/reject, and
inventory/1.1 is still negotiated exactly as before. Core must not import ``connectors``; this test (which may) compares them."""
import json

import pytest

from app.boxes.ingestion.impl import inventory as core
from connectors.sdk import (BlockingIssue, ExternalAsset, ExternalNode, ExternalPoint, InventorySnapshotV11,
                            InventorySnapshotV12, InventoryValidationError)

NOW = "2026-12-17T10:00:00+00:00"
NODES = (ExternalNode("00/S", "server", "S", holds_points=False),
         ExternalNode("00/S/F", "folder", "F", "00/S", "S", holds_points=False),
         ExternalNode("00/S/F/D", "device", "D", "00/S/F", "S / F", {"kind": "x"}, holds_points=True),
         ExternalNode("00/S/Empty", "folder", "Empty", "00/S", "S", holds_points=True))   # holder whose points did not list
POINTS = (ExternalPoint("01/S/F/D/T", "00/S/F/D", "float", "T", "degC"),)


def build(**kw):
    base = dict(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.0.0", generated_at=NOW,
                complete=True, evidence_origin="lab_restored_backup", scope="local_server", local_coverage="complete",
                site_coverage="not_assessed", assets=NODES, points=POINTS)
    return InventorySnapshotV12.build(**{**base, **kw})


VALID = {
    "raw-tree": build(),
    "empty": build(assets=(), points=()),
    "incomplete": build(complete=False, blocking_issues=(BlockingIssue("incomplete_reason", "node_cap", 1),),
                        local_coverage="incomplete"),
}


@pytest.mark.parametrize("name", VALID)
def test_core_accepts_what_the_sdk_builds_with_the_same_hash(name):
    s = VALID[name]
    wire = json.loads(json.dumps(s.to_mapping()))
    got = core.validate_snapshot(wire, source_code="src")
    assert got.content_hash == s.content_hash == core.content_hash(wire) and got.contract_version == "inventory/1.2"
    assert [a["holds_points"] for a in got.assets] == [a.holds_points for a in s.assets]


MUTATIONS = {
    "holds-points-flipped": lambda m: m["assets"][0].update(holds_points=not m["assets"][0]["holds_points"]),
    "holds-points-missing": lambda m: m["assets"][0].pop("holds_points"),
    "holds-points-not-boolean": lambda m: m["assets"][0].update(holds_points=1),
    "node-kind-added": lambda m: m["assets"][0].update(node_kind="building"),
    "point-on-a-folder": lambda m: m["points"][0].update(asset_external_id="00/S/F"),
    "vendor-type-changed": lambda m: m["assets"][1].update(asset_type="floor"),
    "relabelled-1.1": lambda m: m.update(contract_version="inventory/1.1"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_sdk_and_core_both_reject_the_same_mutations(name):
    wire = json.loads(json.dumps(VALID["raw-tree"].to_mapping()))
    MUTATIONS[name](wire)
    if name != "relabelled-1.1":      # that body is not a 1.2 body any more; the 1.1 reader is the right judge
        with pytest.raises(InventoryValidationError):
            InventorySnapshotV12.from_mapping(wire)
    else:
        with pytest.raises(InventoryValidationError):
            InventorySnapshotV11.from_mapping(wire)
    with pytest.raises(core.InventoryRejected):
        core.validate_snapshot(wire, source_code="src")


def test_a_1_1_snapshot_is_accepted_unchanged_and_carries_no_holds_points():
    s = InventorySnapshotV11.build(snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
                                   generated_at=NOW, complete=True, evidence_origin="lab_restored_backup", scope="local_server",
                                   local_coverage="complete", site_coverage="not_assessed", assets=(ExternalAsset("A", "device"),))
    got = core.validate_snapshot(json.loads(json.dumps(s.to_mapping())), source_code="src")
    assert got.contract_version == "inventory/1.1" and got.content_hash == s.content_hash and "holds_points" not in got.assets[0]
    with pytest.raises(core.InventoryRejected) as e:
        core.validate_snapshot({**s.to_mapping(), "contract_version": "inventory/1.9"}, source_code="src")
    assert e.value.code == "CONTRACT_VERSION_UNSUPPORTED"


def test_core_and_sdk_agree_on_the_1_2_version_string():
    from connectors.sdk import inventory_v12 as sdk
    assert core.CONTRACT_VERSION_1_2 == sdk.CONTRACT_VERSION == "inventory/1.2"
    assert core.MAX_ASSETS == sdk.MAX_ASSETS
