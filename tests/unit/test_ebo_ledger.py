"""Request ledger inside --diagnose-out (offline; fake client only)."""
from __future__ import annotations

import os
import json
import stat
import pytest

from connectors.ebo_ews import diagnostics as diag
from connectors.ebo_ews.client import EwsResult, IdError
from connectors.ebo_ews.connector import EboEwsConnector
from tests.unit.test_ebo_diagnostics import StrayEws, load, run
from tests.unit.test_ebo_ews import PASSWORD, TREE, FakeEws, cfg
from tests.unit.test_inventory_snapshot import LiveShapedEws, live_shaped_tree

SENS = ("Srv", "Plant", "AHU1", "Dev0", "Elsewhere", "Trend", "host.example", PASSWORD)


def test_ledger_has_one_row_per_request_in_order_with_the_requested_ids(monkeypatch, capsys, tmp_path):
    fake = FakeEws(TREE)
    run(monkeypatch, capsys, tmp_path, fake)
    rows = load(tmp_path)["requests"]
    assert [r["ordinal"] for r in rows] == list(range(1, len(fake.calls) + 1))
    assert [r["operation"] for r in rows] == [c[0] for c in fake.calls]
    assert [r["requested_ids"] for r in rows] == [list(c[1]) for c in fake.calls]
    assert rows[0]["operation"] == "GetWebServiceInformation" and rows[0]["requested_ids"] == []


def test_error_records_join_to_their_ledger_row_by_ordinal(monkeypatch, capsys, tmp_path):
    fake = StrayEws(TREE, 2, [IdError("00/Elsewhere/X", "TIMEOUT", "timeout")])
    run(monkeypatch, capsys, tmp_path, fake)
    doc = load(tmp_path)
    by_ord = {r["ordinal"]: r for r in doc["requests"]}
    rec = doc["records"][0]
    row = by_ord[rec["ordinal"]]
    assert row["requested_ids"] == ["00/Srv"] and row["errors_returned"] == 1 and row["errors_by_code"] == {"TIMEOUT": 1}
    assert row["errors_for_requested_ids"] == 0  # a stray: the error id was not one of the requested ids
    assert rec["batch_size"] == len(row["requested_ids"])


def test_measured_shape_ledger_names_the_batch_that_carried_the_errors(monkeypatch, capsys, tmp_path):
    run(monkeypatch, capsys, tmp_path, LiveShapedEws(live_shaped_tree()))
    doc = load(tmp_path)
    ordinals = {r["ordinal"] for r in doc["records"]}
    assert len(ordinals) == 1
    row = next(r for r in doc["requests"] if r["ordinal"] in ordinals)
    assert row["errors_returned"] == 92 and row["errors_by_code"] == {"TIMEOUT": 68, "INVALID_REFERENCE": 24}
    assert row["requested_ids"] == ["00/Srv"] and row["items_by_prefix"] == {"00": 26}
    assert sum(r["errors_returned"] for r in doc["requests"]) == len(doc["records"])


def test_retries_whole_request_timeouts_and_paging_are_separate_rows(monkeypatch, capsys, tmp_path):
    fake = FakeEws(TREE, timeouts={"00/Srv/Top": 5}, whole_timeouts=1, page_size=2)
    run(monkeypatch, capsys, tmp_path, fake)
    rows = load(tmp_path)["requests"]
    assert len(rows) == len(fake.calls) and any(r["outcome"] == "request_timeout" for r in rows)
    assert any(r["continuation_page"] for r in rows) and any(r["requested_ids"] == ["00/Srv/Top"] for r in rows)
    failed = [r for r in rows if r["outcome"] == "request_timeout"][0]
    assert len(failed["requested_ids"]) > 1 and failed["items_returned"] == 0


def test_ledger_stores_counts_of_the_response_never_item_ids_or_server_information(monkeypatch, capsys, tmp_path):
    info = {"servername": "SecretServerName", "id": "00/SecretServerName"}
    run(monkeypatch, capsys, tmp_path, FakeEws(TREE, info=info))
    raw = (tmp_path / "d" / "diag.json").read_text()
    rows = load(tmp_path)["requests"]
    assert "SecretServerName" not in json.dumps(rows[0])  # the information response itself is not copied (the root id the probe then asks for is a requested id, as expected)
    assert rows[0]["items_returned"] == 0 and all(set(r["items_by_prefix"]) <= {"00", "01", "02", "03", "11", "x"} for r in rows)
    assert "Plant/AHU1/Temp" not in raw  # point/child ids are not stored


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_nothing_is_printed_the_file_is_0600_and_the_snapshot_is_unchanged(monkeypatch, capsys, tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    code, text = run(monkeypatch, capsys, tmp_path / "a", LiveShapedEws(live_shaped_tree()))
    code2, _ = run(monkeypatch, capsys, tmp_path / "b", LiveShapedEws(live_shaped_tree()), diagnose=False)
    assert "request ledger:" in text and "0 dropped" in text and not any(s in text for s in SENS)
    assert stat.S_IMODE((tmp_path / "a" / "d" / "diag.json").stat().st_mode) == 0o600
    assert code == code2 == 3
    assert json.loads((tmp_path / "a" / "inv.json").read_text())["content_hash"] == json.loads((tmp_path / "b" / "inv.json").read_text())["content_hash"]


def test_without_the_flag_nothing_is_recorded():
    conn = EboEwsConnector(cfg(), FakeEws(TREE), sleep=lambda s: None)
    assert conn._discoverer.diagnostics is None
    assert conn.discover_assets(limit=100).items  # runs fine with no recorder


def test_ledger_cap_is_counted_and_clear_resets_it(monkeypatch):
    r = diag.DiagnosticRecorder()
    monkeypatch.setattr(diag, "MAX_REQUESTS", 2)
    for n in range(5):
        r.add_request({"ordinal": n})
    assert len(r.requests) == 2 and r.as_document()["requests_dropped"] == 3
    r.clear()
    assert r.requests == [] and r.requests_dropped == 0 and r.records == []


def test_probe_still_reads_a_file_with_a_ledger(tmp_path):
    from connectors.ebo_ews import probe as pr
    rec = diag.DiagnosticRecorder()
    rec.add(diag.ErrorRecord(3, "GetContainerItems", "listing", "00/Zz", "TIMEOUT", "00:unrelated", 1, "timeout"))
    rec.add_request({"ordinal": 3, "requested_ids": ["00/Srv"]})
    diag.write_private_json(rec.as_document(), tmp_path / "d.json")
    assert len(pr.load_records(tmp_path / "d.json")) == 1
