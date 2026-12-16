"""InventorySnapshot (inventory/1.0): SDK contract rules and the EBO producer. Synthetic fixtures only."""
from __future__ import annotations

import dataclasses
import json
import os
import stat

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import inventory as inv
from connectors.ebo_ews.client import EwsResult, IdError
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.ebo_ews.discovery import DiscoveryReport
from connectors.sdk import (BlockingIssue, ExternalAsset, ExternalPoint, InventorySnapshot,
                            InventoryValidationError)
from tests.unit.test_ebo_ews import PASSWORD, FakeEws, _env, it

NOW = "2026-12-14T10:00:00+00:00"


def snap(assets=None, points=None, *, complete=True, issues=(), **kw):
    assets = (ExternalAsset("A1", "device", "AHU", None), ExternalAsset("A2", "device", "VAV", "A1")) if assets is None else assets
    points = (ExternalPoint("P1", "A1", "float", "Temp", "degC"), ExternalPoint("P2", "A2", "boolean")) if points is None else points
    base = dict(snapshot_id="s-1", source_code="src", connector_id="vendor.conn", connector_version="1.2.3",
                generated_at=NOW, complete=complete, blocking_issues=tuple(issues), assets=tuple(assets), points=tuple(points))
    return InventorySnapshot.build(**{**base, **kw})


# ------------------------------------------------------------------------- SDK contract
def test_valid_snapshot_round_trips_and_exports_from_sdk():
    s = snap()
    assert s.contract_version == "inventory/1.0" and s.complete and s.content_hash.startswith("sha256:")
    assert InventorySnapshot.from_mapping(json.loads(json.dumps(s.to_mapping()))) == s


def test_no_value_or_timestamp_fields_exist_on_the_contract():
    names = {f.name for f in dataclasses.fields(ExternalPoint)} | {f.name for f in dataclasses.fields(InventorySnapshot)}
    assert not names & {"value", "values", "quality", "timestamp", "observed_at"}


@pytest.mark.parametrize("key", ["value", "Present_Value", "timestamp", "last_updated", "quality"])
def test_metadata_may_not_carry_values_or_timestamps(key):
    with pytest.raises(InventoryValidationError, match="live value or timestamp"):
        snap(points=(ExternalPoint("P1", "A1", "float", metadata={key: 1}),))


def test_metadata_must_be_plain_json():
    with pytest.raises(InventoryValidationError, match="plain JSON"):
        snap(assets=(ExternalAsset("A1", "device", metadata={"k": object()}),), points=())


@pytest.mark.parametrize("bad", ["", "   ", None, 5])
def test_empty_or_non_string_ids_are_rejected(bad):
    with pytest.raises(InventoryValidationError, match="non-empty"):
        snap(assets=(ExternalAsset(bad, "device"),), points=())
    with pytest.raises(InventoryValidationError, match="non-empty"):
        snap(points=(ExternalPoint(bad, "A1", "float"),))


def test_id_length_limit_is_128_and_never_truncates():
    ok = "x" * 128
    s = snap(assets=(ExternalAsset(ok, "device"),), points=(ExternalPoint("P", ok, "float"),))
    assert s.assets[0].external_id == ok
    for bad in (ExternalAsset("x" * 129, "device"),):
        with pytest.raises(InventoryValidationError, match="longer than 128") as e:
            snap(assets=(bad,), points=())
        assert "x" * 20 not in str(e.value)  # the id is not echoed
    with pytest.raises(InventoryValidationError, match="longer than 128"):
        snap(points=(ExternalPoint("y" * 129, "A1", "float"),))
    with pytest.raises(InventoryValidationError, match="longer than 128"):
        snap(assets=(ExternalAsset("A1", "device", parent_external_id="z" * 129),), points=())


def test_duplicate_ids_are_rejected():
    with pytest.raises(InventoryValidationError, match="asset ids must be unique"):
        snap(assets=(ExternalAsset("A1", "d"), ExternalAsset("A1", "d")), points=())
    with pytest.raises(InventoryValidationError, match="point ids must be unique"):
        snap(points=(ExternalPoint("P1", "A1", "float"), ExternalPoint("P1", "A2", "float")))


def test_point_and_parent_references_must_resolve():
    with pytest.raises(InventoryValidationError, match="every point must reference a listed asset"):
        snap(points=(ExternalPoint("P1", "NOPE", "float"),))
    with pytest.raises(InventoryValidationError, match="every parent asset must be a listed asset"):
        snap(assets=(ExternalAsset("A1", "d", parent_external_id="NOPE"),), points=())
    with pytest.raises(InventoryValidationError, match="own parent"):
        snap(assets=(ExternalAsset("A1", "d", parent_external_id="A1"),), points=())
    with pytest.raises(InventoryValidationError, match="cycle"):
        snap(assets=(ExternalAsset("A1", "d", parent_external_id="A2"), ExternalAsset("A2", "d", parent_external_id="A1")), points=())


def test_complete_is_impossible_with_blocking_issues_and_incomplete_must_explain_itself():
    issue = BlockingIssue("error_code", "TIMEOUT", 2)
    with pytest.raises(InventoryValidationError, match="complete=True is not allowed"):
        snap(complete=True, issues=(issue,))
    with pytest.raises(InventoryValidationError, match="must say why"):
        snap(complete=False)
    assert snap(complete=False, issues=(issue,)).complete is False


@pytest.mark.parametrize("kw", [dict(kind="Bad Kind", code="X", count=1), dict(kind="k", code="has space", count=1),
                                dict(kind="k", code="x", count=0), dict(kind="k", code="x", count=True)])
def test_blocking_issue_rejects_untidy_values(kw):
    with pytest.raises(InventoryValidationError):
        BlockingIssue(**kw)


@pytest.mark.parametrize("kw", [dict(source_code="Bad Code"), dict(connector_id="X"), dict(connector_version="1.2"),
                                dict(generated_at="2026-12-14T10:00:00"), dict(generated_at="2026-12-14T10:00:00+02:00"),
                                dict(snapshot_id="")])
def test_header_fields_are_validated(kw):
    with pytest.raises(InventoryValidationError):
        snap(**kw)


def test_wrong_contract_version_is_rejected():
    m = snap().to_mapping() | {"contract_version": "inventory/2.0"}
    with pytest.raises(InventoryValidationError, match="inventory/1.0"):
        InventorySnapshot.from_mapping(m)


# ------------------------------------------------------------------------- hash
def test_hash_is_deterministic_and_order_independent():
    a, b = snap(), snap(assets=tuple(reversed(snap().assets)), points=tuple(reversed(snap().points)))
    assert a.content_hash == b.content_hash == snap().content_hash


def test_hash_excludes_run_identity_fields_only():
    base = snap()
    assert snap(snapshot_id="other", generated_at="2027-01-01T00:00:00+00:00").content_hash == base.content_hash
    for change in (dict(source_code="src2"), dict(connector_version="1.2.4"), dict(connector_id="vendor.other"),
                   dict(points=(ExternalPoint("P1", "A1", "float", "Temp", "degF"), ExternalPoint("P2", "A2", "boolean"))),
                   dict(assets=(ExternalAsset("A1", "device", "AHU", None), ExternalAsset("A2", "device", "VAV2", "A1"))),
                   dict(complete=False, issues=(BlockingIssue("k", "c", 1),))):
        assert snap(**change).content_hash != base.content_hash


@pytest.mark.parametrize("edit", [
    lambda m: m["assets"][0].__setitem__("name", "tampered"),
    lambda m: m["points"][0].__setitem__("unit", "tampered"),
    lambda m: m["points"].pop(),
    lambda m: m.__setitem__("source_code", "other"),
    lambda m: m.__setitem__("connector_version", "9.9.9"),
])
def test_tampering_with_hashed_content_is_detected(edit):
    m = json.loads(json.dumps(snap().to_mapping()))
    edit(m)
    with pytest.raises(InventoryValidationError, match="content_hash does not match"):
        InventorySnapshot.from_mapping(m)


def test_flipping_complete_or_dropping_issues_is_detected():
    m = json.loads(json.dumps(snap(complete=False, issues=(BlockingIssue("k", "c", 1),)).to_mapping()))
    m["complete"], m["blocking_issues"] = True, []
    with pytest.raises(InventoryValidationError, match="content_hash does not match"):
        InventorySnapshot.from_mapping(m)


def test_unknown_or_missing_fields_are_rejected():
    m = snap().to_mapping()
    with pytest.raises(InventoryValidationError, match="mismatch"):
        InventorySnapshot.from_mapping(m | {"values": []})
    with pytest.raises(InventoryValidationError, match="unknown fields"):
        InventorySnapshot.from_mapping(m | {"points": [m["points"][0] | {"value": 1}]})


# ------------------------------------------------------------------------- EBO producer (synthetic live-shaped fixture)
def live_shaped_tree():
    """1 root, 26 device assets, 805 points (25 x 31 + 1 x 30)."""
    tree = {"00/Srv": [it(f"00/Srv/Dev{n:02d}", typ="device") for n in range(26)]}
    for n in range(26):
        count = 30 if n == 25 else 31
        tree[f"00/Srv/Dev{n:02d}"] = [it(f"11/Srv/Dev{n:02d}/P{k:03d}", typ="double") for k in range(count)]
    return tree


class LiveShapedEws(FakeEws):
    """Adds, once, the measured error shape to the first real listing: 68 TIMEOUT for ids nobody requested and 24
    INVALID_REFERENCE for history-prefixed ids under the requested container."""

    def get_container_items(self, ids, more_data_ref=None):
        res = super().get_container_items(ids, more_data_ref)
        if len(self.ops("GetContainerItems")) != 2:  # call 1 is the root probe; call 2 is the first real listing
            return res
        extra = tuple(IdError(f"00/Elsewhere/Node{k}", "TIMEOUT", "timeout") for k in range(68)) \
            + tuple(IdError(f"03/Srv/Trend{k}", "INVALID_REFERENCE", "invalid reference") for k in range(24))
        return EwsResult(res.items, res.errors + extra, res.more_data_ref)


def run_cli(monkeypatch, capsys, out, fake):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "EboEwsConnector", lambda config: EboEwsConnector(config, fake, sleep=lambda s: None))
    code = cli.main(["discover", "--out", str(out)])
    shown = capsys.readouterr()
    return code, shown.out + shown.err


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_measured_shape_is_preserved_incomplete_and_blocking(monkeypatch, capsys, tmp_path):
    out = tmp_path / "d" / "inventory.json"
    code, text = run_cli(monkeypatch, capsys, out, LiveShapedEws(live_shaped_tree()))
    snapshot = InventorySnapshot.from_mapping(json.loads(out.read_text()))
    assert code == 3 and snapshot.complete is False
    assert (len(snapshot.assets), len(snapshot.points)) == (26, 805)
    got = {(i.kind, i.code): i.count for i in snapshot.blocking_issues}
    # both error groups, by code, by relation, and as incomplete reasons
    assert got[("error_code", "TIMEOUT")] == 68 and got[("error_code", "INVALID_REFERENCE")] == 24
    assert got[("error_relation", "00:unrelated")] == 68 and got[("error_relation", "03:child_of_requested")] == 24
    assert got[("incomplete_reason", "unrelated_error")] == 68 and got[("incomplete_reason", "item_error")] == 24
    assert "complete=false" in text and "error results by code: invalid_reference=24, timeout=68" in text
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    # counts-only terminal output: no id, name, host or secret
    assert not any(s in text for s in ("Srv", "Dev0", "Elsewhere", "Trend", "Node", "host.example", PASSWORD))


def test_clean_run_gives_a_complete_snapshot(monkeypatch, capsys, tmp_path):
    from tests.unit.test_ebo_ews import TREE
    out = tmp_path / "inventory.json"
    code, _ = run_cli(monkeypatch, capsys, out, FakeEws(TREE))
    s = InventorySnapshot.from_mapping(json.loads(out.read_text()))
    assert code == 0 and s.complete and s.blocking_issues == () and (len(s.assets), len(s.points)) == (5, 7)
    assert s.source_code == "ebo-ews" and s.connector_id == "anzma.ebo-ews"
    assert all(a.parent_external_id in (None, *(x.external_id for x in s.assets)) for a in s.assets)


def test_recovered_timeout_leaves_no_issue_but_persistent_one_blocks(monkeypatch, capsys, tmp_path):
    from tests.unit.test_ebo_ews import TREE
    code, _ = run_cli(monkeypatch, capsys, tmp_path / "a.json", FakeEws(TREE, timeouts={"00/Srv/Plant": 1}))
    assert code == 0  # existing rule: a retry that recovers is complete
    code, _ = run_cli(monkeypatch, capsys, tmp_path / "b.json", FakeEws(TREE, timeouts={"00/Srv/Plant": 5}))
    s = InventorySnapshot.from_mapping(json.loads((tmp_path / "b.json").read_text()))
    assert code == 3 and not s.complete
    assert {(i.kind, i.code) for i in s.blocking_issues} >= {("incomplete_reason", "container_timeout"), ("error_code", "TIMEOUT")}


def test_unknown_error_and_unattributed_error_stay_blocking():
    rep = DiscoveryReport()
    rep.error_codes["Weird Code/with id 00/Srv/x"] += 3
    rep.error_relations["99:unrelated"] += 1
    issues = inv.blocking_issues(rep, discovery_complete=False)
    assert ("error_code", "unknown", 3) in {(i.kind, i.code, i.count) for i in issues}
    assert ("error_relation", "99:unrelated", 1) in {(i.kind, i.code, i.count) for i in issues}
    assert not any("Srv" in i.code for i in issues)


def test_incomplete_without_stated_reason_still_blocks_and_reasons_alone_block_even_if_discovery_says_complete():
    s = inv.build_snapshot([], [], DiscoveryReport(), discovery_complete=False)
    assert not s.complete and s.blocking_issues[0].code == "discovery_incomplete_unspecified"
    rep = DiscoveryReport()
    rep.incomplete_reasons["unrelated_error"] += 1
    assert not inv.build_snapshot([], [], rep, discovery_complete=True).complete


def test_cli_rejects_invalid_inventory_without_writing_or_printing_ids(monkeypatch, capsys, tmp_path):
    long_id = "00/Srv/" + "L" * 140
    tree = {"00/Srv": [it(long_id, typ="device")], long_id: [it("11/Srv/" + "L" * 140 + "/P", typ="double")]}
    out = tmp_path / "inventory.json"
    code, text = run_cli(monkeypatch, capsys, out, FakeEws(tree))
    assert code == 4 and not out.exists() and "longer than 128" in text and "LLLL" not in text


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_write_replaces_a_loose_existing_file_with_0600_and_leaves_no_temp(tmp_path):
    out = tmp_path / "inventory.json"
    out.write_text("old")
    os.chmod(out, 0o644)
    inv.write_snapshot(snap(), out)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert InventorySnapshot.from_mapping(json.loads(out.read_text())) == snap(snapshot_id="s-1")
    assert [p.name for p in tmp_path.iterdir()] == ["inventory.json"]


def test_snapshot_has_no_point_values_or_telemetry_timestamps():
    from tests.unit.test_ebo_ews import TREE
    fake = FakeEws(TREE)
    conn = EboEwsConnector(__import__("tests.unit.test_ebo_ews", fromlist=["cfg"]).cfg(), fake, sleep=lambda s: None)
    assets, cursor = [], None
    while True:
        page = conn.discover_assets(cursor=cursor, limit=100)
        assets += page.items
        cursor = page.next_cursor
        if not cursor:
            break
    points = [p for a in assets for p in conn.discover_points(a.external_id, limit=100).items]
    text = json.dumps(inv.build_snapshot(assets, points, conn.report, discovery_complete=True).to_mapping())
    assert '"value"' not in text and "timestamp" not in text
