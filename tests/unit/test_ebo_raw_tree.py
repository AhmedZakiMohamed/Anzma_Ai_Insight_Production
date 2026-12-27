"""EBO raw tree (inventory/1.2): the Discoverer keeps the value-less containers it already walks. The walk, limits, cursor and the
``discover_assets`` result are unchanged; nothing is classified. Uses the fake EWS tree of test_ebo_ews (no network)."""
from __future__ import annotations

from connectors.ebo_ews import discovery as disc
from connectors.ebo_ews import inventory as inv
from connectors.sdk import ExternalNode, InventorySnapshotV12
from tests.unit.test_ebo_ews import ALL_ASSETS, FakeEws, all_assets, connector, walk, walk_from

EXPECTED = {   # id -> (vendor type, parent = nearest listed container, holds_points)
    "00/Srv": ("server", None, False),
    "00/Srv/Plant": ("folder", "00/Srv", True),
    "00/Srv/Plant/AHU1": ("device", "00/Srv/Plant", True),
    "00/Srv/Plant/Prog": ("mentaprogram", "00/Srv/Plant", True),
    "00/Srv/Plant/Floor1": ("folder", "00/Srv/Plant", False),
    "00/Srv/Plant/Floor1/VAV1": ("device", "00/Srv/Plant/Floor1", True),
    "00/Srv/Top": ("folder", "00/Srv", True),
}


def full_walk(limit=100, **kw):
    conn, fake = connector(**kw)
    pages = walk(conn, limit)
    return conn, fake, pages


def test_value_less_containers_become_raw_nodes_with_vendor_type_and_container_parent():
    conn, _, pages = full_walk()
    nodes = {n.external_id: n for n in conn.raw_nodes()}
    assert {k: (n.asset_type, n.parent_external_id, n.holds_points) for k, n in nodes.items()} == EXPECTED
    assert all(isinstance(n, ExternalNode) for n in nodes.values())
    assert nodes["00/Srv/Plant/Floor1"].name == "Floor 1" and nodes["00/Srv/Plant/Floor1/VAV1"].location == "Srv / Plant / Floor 1"
    assert nodes["00/Srv/Plant/Prog"].metadata == {"kind": "program"}
    assert "00/Srv/Plant/Draw" not in nodes                      # drawings are never expanded: not listed, not emitted


def test_the_asset_output_is_exactly_what_it_was():
    conn, _, pages = full_walk()
    assets = {a.external_id: a for a in all_assets(pages)}
    assert set(assets) == ALL_ASSETS and pages[-1].complete
    assert assets["00/Srv/Plant/Floor1/VAV1"].parent_external_id == "00/Srv/Plant"      # still skips the value-less Floor1
    assert not any(isinstance(a, ExternalNode) for a in assets.values())
    assert {n.external_id for n in conn.raw_nodes() if n.holds_points} == ALL_ASSETS      # holders == the assets, same ids


def test_the_walk_cursor_and_limits_do_not_change_with_raw_nodes():
    one, fake_one, pages_one = full_walk(limit=1)
    big, fake_big, _ = full_walk(limit=100)
    assert {n.external_id for n in one.raw_nodes()} == {n.external_id for n in big.raw_nodes()} == set(EXPECTED)
    assert len(pages_one) > 1 and sorted(a.external_id for a in all_assets(pages_one)) == sorted(ALL_ASSETS)
    capped, _ = connector(max_nodes=3)
    page = capped.discover_assets(limit=100)
    assert not page.complete and {n.external_id for n in capped.raw_nodes()} < set(EXPECTED)   # a partial walk is a partial tree


def test_a_failed_container_is_not_emitted_and_the_snapshot_says_incomplete():
    conn, fake = connector(FakeEws(invalid={"00/Srv/Top"}))
    pages = walk(conn)
    assert "00/Srv/Top" not in {n.external_id for n in conn.raw_nodes()} and not pages[-1].complete


def test_a_walk_resumed_in_a_new_connector_still_names_a_container_parent():
    first, _ = connector()
    page = first.discover_assets(limit=1)
    second, _ = connector()                               # a new process: no memory of who listed whom
    rest = walk_from(second, page.next_cursor, 1)
    nodes = {n.external_id: n for n in second.raw_nodes()}
    ids = set(nodes)
    assert nodes and all(n.parent_external_id is None or n.parent_external_id in ids for n in nodes.values())   # never an unlisted parent
    assert second.report.incomplete_reasons[disc.PARENT_UNLISTED] > 0 and not rest[-1].complete
    snap = inv.build_snapshot_v12(second.raw_nodes(), [], second.report, discovery_complete=rest[-1].complete,
                                  evidence_origin="lab_restored_backup", source_code="EBO-SYNTH")    # must build, not raise
    assert not snap.complete and ("incomplete_reason", "parent_unlisted") in {(i.kind, i.code) for i in snap.blocking_issues}


def test_a_walk_resumed_in_the_same_process_needs_no_reason():
    conn, _ = connector()
    page = conn.discover_assets(limit=1)
    rest = walk_from(conn, page.next_cursor, 1)
    assert rest[-1].complete and conn.report.incomplete_reasons[disc.PARENT_UNLISTED] == 0
    assert {n.external_id: n.parent_external_id for n in conn.raw_nodes()}["00/Srv/Plant/Floor1/VAV1"] == "00/Srv/Plant/Floor1"


def test_a_walk_root_below_the_server_has_no_parent_and_the_snapshot_builds():
    conn, _ = connector(root_id="00/Srv/Plant")
    pages = walk(conn)
    nodes = {n.external_id: n for n in conn.raw_nodes()}
    assert nodes["00/Srv/Plant"].parent_external_id is None and "00/Srv" not in nodes
    points = [p for a in all_assets(pages) for p in conn.discover_points(a.external_id, limit=100).items]
    snap = inv.build_snapshot_v12(conn.raw_nodes(), points, conn.report, discovery_complete=pages[-1].complete,
                                  evidence_origin="lab_restored_backup", source_code="EBO-SYNTH")
    assert snap.complete and len(snap.assets) == len(nodes)


def test_build_snapshot_v11_refuses_raw_tree_nodes():
    import pytest
    from connectors.sdk import InventoryValidationError
    conn, _, pages = full_walk()
    with pytest.raises(InventoryValidationError):
        inv.build_snapshot_v11(conn.raw_nodes(), [], conn.report, discovery_complete=True, evidence_origin="lab_restored_backup")
    assert inv.build_snapshot_v11(all_assets(pages), [], conn.report, discovery_complete=True,
                                  evidence_origin="lab_restored_backup").contract_version == "inventory/1.1"


def test_a_new_walk_starts_a_fresh_tree():
    conn, _, _ = full_walk()
    first = conn.raw_nodes()
    walk(conn)
    assert conn.raw_nodes() == first


def test_the_v1_2_snapshot_carries_the_raw_tree_and_is_valid():
    conn, _, pages = full_walk()
    points = []
    for a in all_assets(pages):
        points += list(conn.discover_points(a.external_id, limit=100).items)
    snap = inv.build_snapshot_v12(conn.raw_nodes(), points, conn.report, discovery_complete=pages[-1].complete,
                                  evidence_origin="lab_restored_backup", source_code="EBO-SYNTH")
    assert isinstance(snap, InventorySnapshotV12) and snap.contract_version == "inventory/1.2" and snap.complete
    ids = {a["external_id"]: a for a in snap.to_mapping()["assets"]}
    assert set(ids) == set(EXPECTED) and ids["00/Srv/Plant/Floor1"]["holds_points"] is False
    assert not any("node_kind" in a or "kind" in a for a in ids.values())        # no classification field exists
