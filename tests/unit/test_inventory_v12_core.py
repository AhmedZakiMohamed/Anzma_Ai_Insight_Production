"""inventory/1.2 on the Core side: acceptance next to 1.1 (fake store, no database), what the DB box's insert is given, the
Discovery adapter on a raw tree, and the whole chain EBO fixture -> v1.2 snapshot -> Core -> adapter -> tree with a no_data gap.
The SQL itself is NOT executed here (no PostgreSQL): see tests/integration/test_inventory_v12_snapshots.py."""
from __future__ import annotations

import json

import pytest

from app.boxes.db.impl import inventory_rows
from app.boxes.discovery.impl import adapter, engine
from app.boxes.ingestion.api import IngestionError
from connectors.ebo_ews import inventory as ebo_inv
from tests.unit.test_core_inventory import AUTH, body, world  # noqa: F401  (world is a fixture)
from tests.unit.test_ebo_ews import all_assets, connector, walk


def wire(snapshot):
    return json.loads(json.dumps(snapshot.to_mapping()))


def ebo_v12(source="src"):
    conn, _ = connector()
    pages = walk(conn)
    points = [p for a in all_assets(pages) for p in conn.discover_points(a.external_id, limit=100).items]
    return ebo_inv.build_snapshot_v12(conn.raw_nodes(), points, conn.report, discovery_complete=pages[-1].complete,
                                      evidence_origin="lab_restored_backup", source_code=source)


def inventory_rows_of(stored, *, mapped=()):
    """What DB.inventory_nodes would return for a stored snapshot (same shape as the SQL's result)."""
    held = {}
    for p in stored["points"]:
        held[p["asset_external_id"]] = held.get(p["asset_external_id"], 0) + 1
    return [{"external_id": a["external_id"], "asset_type": a["asset_type"], "name": a["name"],
             "parent_external_id": a["parent_external_id"], "location": a["location"],
             "point_count": held.get(a["external_id"], 0), "unmapped": a["external_id"] not in mapped}
            for a in sorted(stored["assets"], key=lambda a: a["external_id"])]


# ----------------------------------------------------------------------------- Core accepts 1.1 and 1.2
def test_core_stores_a_1_2_raw_tree_and_a_1_1_snapshot_side_by_side(world):
    store, ingest = world
    out12 = ingest.submit_inventory_snapshot(AUTH, wire(ebo_v12()))
    out11 = ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="old", generated_at="2026-12-14T09:00:00Z"))
    assert out12.result["authority"] == "authoritative_local" and not out12.replay
    s12, s11 = store.snapshots[1], store.snapshots[2]
    assert s12["contract_version"] == "inventory/1.2" and s11["contract_version"] == "inventory/1.1"
    assert all(isinstance(a["holds_points"], bool) for a in s12["assets"]) and "holds_points" not in s11["assets"][0]
    assert s12["asset_count"] == 7 and out11.result["scope"] == "local_server"        # 1.1 answer shape unchanged
    assert set(out12.result) == set(out11.result)                                      # no new key on the wire answer


def test_a_1_2_replay_is_idempotent_and_a_version_change_of_the_same_id_is_a_conflict(world):
    store, ingest = world
    snap = ebo_v12()
    ingest.submit_inventory_snapshot(AUTH, wire(snap))
    assert ingest.submit_inventory_snapshot(AUTH, wire(snap)).replay and len(store.snapshots) == 1
    other = body(snapshot_id=snap.snapshot_id)
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, other)
    assert e.value.status == 409 and e.value.code == "SNAPSHOT_ID_REUSED"


@pytest.mark.parametrize("mutate", [lambda m: m["assets"][0].pop("holds_points"),
                                    lambda m: m["assets"][0].update(holds_points="true"),
                                    lambda m: m["points"][0].update(asset_external_id="00/Srv/Plant/Floor1")])
def test_core_refuses_a_bad_1_2_body_and_stores_nothing(world, mutate):
    store, ingest = world
    m = wire(ebo_v12())
    mutate(m)
    with pytest.raises(IngestionError) as e:
        ingest.submit_inventory_snapshot(AUTH, m)
    assert e.value.status == 422 and not store.snapshots


# ----------------------------------------------------------------------------- the DB box insert (parameters only)
class _Cur:
    def __init__(self):
        self.sql, self.many = [], []

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

    def fetchone(self):
        return {"snapshot_pk": 5}

    def executemany(self, sql, rows):
        self.many.append((sql, list(rows)))


def _insert(snapshot):
    cur = _Cur()
    row = {"snapshot_id": "s", "connector_id": "c", "connector_version": "1.0.0", "generated_at": "t", "evidence_origin": "o",
           "scope": "local_server", "complete": True, "local_coverage": "complete", "site_coverage": "not_assessed",
           "content_hash": "h", "evidence_digest": None, "issues": (), "assets": snapshot["assets"], "points": []}
    row.update({k: v for k, v in snapshot.items() if k == "contract_version"})
    inventory_rows.insert_inventory_snapshot(cur, 1, row, authority="observed", authority_reason="x")
    return cur


def test_the_insert_stores_the_contract_version_and_holds_points():
    assets = [{"external_id": "F", "asset_type": "folder", "name": None, "parent_external_id": None, "location": None,
               "metadata": None, "holds_points": False}]
    cur = _insert({"contract_version": "inventory/1.2", "assets": assets})
    assert "inventory/1.1" not in cur.sql[0][0] and cur.sql[0][1][2] == "inventory/1.2"
    sql, rows = cur.many[0]
    assert "holds_points" in sql and rows[0][-1] is False


def test_a_1_1_insert_keeps_1_1_and_stores_holds_points_as_null():
    assets = [{"external_id": "A", "asset_type": "d", "name": None, "parent_external_id": None, "location": None, "metadata": None}]
    cur = _insert({"assets": assets})
    assert cur.sql[0][1][2] == "inventory/1.1" and cur.many[0][1][0][-1] is None


# ----------------------------------------------------------------------------- Discovery adapter
def test_adapter_turns_folders_into_raw_nodes_with_no_points_and_a_1_1_snapshot_reads_as_before(world):
    store, ingest = world
    ingest.submit_inventory_snapshot(AUTH, wire(ebo_v12()))
    nodes, unmapped = adapter.nodes_from_inventory(inventory_rows_of(store.snapshots[1]), complete=True)
    by_id = {n.external_id: n for n in nodes}
    assert by_id["00/Srv/Plant/Floor1"].point_count == 0 and by_id["00/Srv/Plant/Floor1"].vendor_type == "folder"
    assert by_id["00/Srv/Plant/Floor1"].parent_external_id == "00/Srv/Plant" and by_id["00/Srv/Plant/Floor1"].path == "Srv / Plant"
    assert by_id["00/Srv"].vendor_type == "server" and by_id["00/Srv"].parent_external_id is None
    assert unmapped == {k: v.point_count for k, v in by_id.items() if v.point_count}   # nothing mapped yet: every holder reports unmapped
    ingest.submit_inventory_snapshot(AUTH, body(snapshot_id="old11", generated_at="2026-12-14T09:00:00Z"))
    old, _ = adapter.nodes_from_inventory(inventory_rows_of(store.snapshots[2]), complete=True)
    assert [(n.external_id, n.vendor_type, n.point_count) for n in old] == [("A1", "device", 0)]


def test_end_to_end_ebo_fixture_to_a_tree_with_a_no_data_folder_gap(world):
    store, ingest = world
    ingest.submit_inventory_snapshot(AUTH, wire(ebo_v12()))                           # EBO fixture -> v1.2 -> Core
    stored = store.snapshots[1]
    nodes, unmapped = adapter.nodes_from_inventory(inventory_rows_of(stored), complete=stored["complete"])
    tree = {n.external_id: n for n in engine.build_tree(nodes, unmapped)}
    gaps = {(g.external_id, g.reason) for g in engine.gap_list(list(tree.values()))}
    assert ("00/Srv/Plant/Floor1", "no_data") in gaps and ("00/Srv", "no_data") in gaps        # folders with no data are visible
    assert ("00/Srv/Plant/AHU1", "no_data") not in gaps and tree["00/Srv/Plant/AHU1"].point_count == 2
    assert tree["00/Srv/Plant/Floor1/VAV1"].parent_external_id == "00/Srv/Plant/Floor1"       # the real container parent, not the asset one
    assert all(n.kind == "unclassified" for n in tree.values())                                # nothing classified yet (slice 3)


def test_a_partial_1_2_snapshot_never_claims_no_data(world):
    store, ingest = world
    conn, _ = connector()
    walk(conn)
    partial = ebo_inv.build_snapshot_v12(conn.raw_nodes(), [], conn.report, discovery_complete=False,
                                         evidence_origin="lab_restored_backup", source_code="src")
    ingest.submit_inventory_snapshot(AUTH, wire(partial))
    stored = store.snapshots[1]
    nodes, unmapped = adapter.nodes_from_inventory(inventory_rows_of(stored), complete=stored["complete"])
    assert not stored["complete"] and not [g for g in engine.gap_list(engine.build_tree(nodes, unmapped)) if g.reason == "no_data"]
