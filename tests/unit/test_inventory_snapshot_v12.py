"""inventory/1.2 (raw tree): SDK rules, 1.1 compatibility and version handling. Synthetic data only."""
from __future__ import annotations

import json

import pytest

from connectors.sdk import (ExternalAsset, ExternalNode, ExternalPoint, InventorySnapshotV11, InventorySnapshotV12,
                            InventoryValidationError, parse_inventory_snapshot, parse_snapshot)

NOW = "2026-12-17T10:00:00+00:00"


def nodes():
    return (ExternalNode("00/Site", "server", "Site", holds_points=False),
            ExternalNode("00/Site/Floor1", "folder", "Floor1", "00/Site", "Site", holds_points=False),
            ExternalNode("00/Site/Floor1/Ahu", "mentaprogram", "Ahu", "00/Site/Floor1", "Site / Floor1", {"kind": "program"},
                         holds_points=True))


def snap12(**kw):
    base = dict(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.2.3", generated_at=NOW,
                complete=True, evidence_origin="lab_restored_backup", scope="local_server", local_coverage="complete",
                site_coverage="not_assessed", assets=nodes(),
                points=(ExternalPoint("01/Site/Floor1/Ahu/T", "00/Site/Floor1/Ahu", "float", "T", "degC"),))
    return InventorySnapshotV12.build(**{**base, **kw})


def test_a_raw_tree_with_folders_round_trips_and_keeps_vendor_types():
    s = snap12()
    assert s.contract_version == "inventory/1.2"
    again = InventorySnapshotV12.from_mapping(json.loads(json.dumps(s.to_mapping())))
    assert again == s and parse_snapshot(s.to_mapping()) == s
    by_id = {a["external_id"]: a for a in s.to_mapping()["assets"]}
    assert by_id["00/Site/Floor1"]["asset_type"] == "folder" and by_id["00/Site/Floor1"]["holds_points"] is False
    assert by_id["00/Site/Floor1"]["parent_external_id"] == "00/Site" and by_id["00/Site/Floor1/Ahu"]["holds_points"] is True


def test_holds_points_has_no_default_and_must_be_boolean():
    with pytest.raises(TypeError):
        ExternalNode("a", "folder")                                 # type: ignore[call-arg]
    with pytest.raises(InventoryValidationError):
        snap12(assets=(ExternalNode("a", "folder", holds_points="yes"),), points=())   # type: ignore[arg-type]
    with pytest.raises(InventoryValidationError):                   # a plain 1.1 asset is not a 1.2 node
        snap12(assets=(ExternalAsset("a", "folder"),), points=())


def test_a_point_may_only_reference_a_node_that_holds_points():
    with pytest.raises(InventoryValidationError):
        snap12(points=(ExternalPoint("p", "00/Site/Floor1", "float"),))


def test_the_1_1_rules_still_apply_to_nodes():
    with pytest.raises(InventoryValidationError):                   # dangling parent
        snap12(assets=(ExternalNode("a", "folder", parent_external_id="zz", holds_points=False),), points=())
    with pytest.raises(InventoryValidationError):                   # cycle
        snap12(assets=(ExternalNode("a", "f", parent_external_id="b", holds_points=False),
                       ExternalNode("b", "f", parent_external_id="a", holds_points=False)), points=())
    with pytest.raises(InventoryValidationError):                   # duplicate id
        snap12(assets=(ExternalNode("a", "f", holds_points=False),) * 2, points=())
    with pytest.raises(InventoryValidationError):                   # complete needs no blocking issue
        from connectors.sdk import BlockingIssue
        snap12(blocking_issues=(BlockingIssue("k", "c", 1),))


def test_a_tampered_or_incomplete_1_2_mapping_is_rejected():
    m = snap12().to_mapping()
    flipped = json.loads(json.dumps(m))
    flipped["assets"][0]["holds_points"] = not flipped["assets"][0]["holds_points"]
    with pytest.raises(InventoryValidationError):                   # hash covers holds_points
        InventorySnapshotV12.from_mapping(flipped)
    missing = json.loads(json.dumps(m))
    del missing["assets"][0]["holds_points"]
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV12.from_mapping(missing)
    extra = json.loads(json.dumps(m))
    extra["assets"][0]["node_kind"] = "building"                    # the connector may not classify; unknown fields refused
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV12.from_mapping(extra)


def test_versions_do_not_cross_over():
    s12 = snap12()
    as_11 = {**s12.to_mapping(), "contract_version": "inventory/1.1"}
    with pytest.raises(InventoryValidationError):                   # a 1.2 body relabelled 1.1 (extra field, other hash)
        InventorySnapshotV11.from_mapping(as_11)
    s11 = InventorySnapshotV11.build(snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
                                     generated_at=NOW, complete=True, evidence_origin="lab_restored_backup", scope="local_server",
                                     local_coverage="complete", site_coverage="not_assessed",
                                     assets=(ExternalAsset("a", "device"),))
    assert s11.contract_version == "inventory/1.1" and "holds_points" not in s11.to_mapping()["assets"][0]
    assert parse_snapshot(s11.to_mapping()) == s11
    with pytest.raises(InventoryValidationError):
        InventorySnapshotV12.from_mapping(s11.to_mapping())
    with pytest.raises(InventoryValidationError):                   # the 1.1 reader does not read 1.2 (unchanged behaviour)
        parse_inventory_snapshot(s12.to_mapping())
    with pytest.raises(InventoryValidationError):
        parse_snapshot({"contract_version": "inventory/9.9"})


def test_the_1_1_hash_is_unchanged_by_the_1_2_hooks():
    s11 = InventorySnapshotV11.build(snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
                                     generated_at=NOW, complete=True, evidence_origin="lab_restored_backup", scope="local_server",
                                     local_coverage="complete", site_coverage="not_assessed",
                                     assets=(ExternalAsset("a", "device"),))
    assert s11.content_hash == "sha256:" + __import__("hashlib").sha256(json.dumps(
        {"contract_version": "inventory/1.1", "source_code": "src", "connector_id": "vendor.conn", "connector_version": "1.0.0",
         "complete": True, "blocking_issues": [], "assets": [{"external_id": "a", "asset_type": "device", "name": None,
         "parent_external_id": None, "location": None, "metadata": None}], "points": [], "evidence_origin": "lab_restored_backup",
         "scope": "local_server", "coverage": {"local": "complete", "site": "not_assessed"}, "evidence_digest": None},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def test_a_raw_tree_over_the_asset_cap_is_refused_and_1_1_is_not_capped_here():
    from connectors.sdk import inventory_v12
    many = tuple(ExternalNode(f"n{i}", "folder", holds_points=False) for i in range(inventory_v12.MAX_ASSETS + 1))
    with pytest.raises(InventoryValidationError):
        snap12(assets=many, points=())
    assert len(snap12(assets=many[:-1], points=()).assets) == inventory_v12.MAX_ASSETS


def test_fixed_1_1_hash_vector_so_any_future_drift_is_caught():
    s = InventorySnapshotV11.build(
        snapshot_id="s", source_code="src", connector_id="vendor.conn", connector_version="1.0.0",
        generated_at="2026-12-14T10:00:00+00:00", complete=True, evidence_origin="lab_restored_backup", scope="local_server",
        local_coverage="complete", site_coverage="not_assessed",
        assets=(ExternalAsset("A1", "device", "AHU", None, "L1", {"floor": 1}), ExternalAsset("A2", "device", "VAV", "A1")),
        points=(ExternalPoint("P1", "A1", "float", "Temp", "degC"),))
    assert s.content_hash == "sha256:1348b8e5bfef17a6c442dbaf9fe2e5ca40b685d7a59a294e9d20aae64bac518a"
