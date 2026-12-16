"""T0 opt-in error diagnostics (--diagnose-out). Synthetic fixtures only; no live requests."""
from __future__ import annotations

import json
import os
import stat

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import diagnostics as diag
from connectors.ebo_ews.client import AuthenticationFailed, EwsResult, IdError
from connectors.ebo_ews.connector import EboEwsConnector
from connectors.sdk import InventorySnapshot
from tests.unit.test_ebo_ews import PASSWORD, TREE, FakeEws, _env, it
from tests.unit.test_inventory_snapshot import LiveShapedEws, live_shaped_tree

SENSITIVE = ("Srv", "Plant", "AHU1", "Dev0", "Elsewhere", "Trend", "Node", "host.example", PASSWORD)


def run(monkeypatch, capsys, tmp_path, fake, *extra, diagnose=True):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "EboEwsConnector", lambda config: EboEwsConnector(config, fake, sleep=lambda s: None))
    args = ["discover", "--out", str(tmp_path / "inv.json")]
    if diagnose:
        args += ["--diagnose-out", str(tmp_path / "d" / "diag.json")]
    code = cli.main(args + list(extra))
    shown = capsys.readouterr()
    return code, shown.out + shown.err


def load(tmp_path):
    return json.loads((tmp_path / "d" / "diag.json").read_text())


class StrayEws(FakeEws):
    """Adds stray errors to GetContainerItems call number ``at`` (1 = root probe, 2 = first real listing = request ordinal 3)."""
    def __init__(self, tree, at, errors, **kw):
        super().__init__(tree, **kw)
        self.at, self.extra = at, errors

    def get_container_items(self, ids, more_data_ref=None):
        res = super().get_container_items(ids, more_data_ref)
        if len(self.ops("GetContainerItems")) == self.at:
            return EwsResult(res.items, res.errors + tuple(self.extra), res.more_data_ref)
        return res


# ----------------------------------------------------------------------------- attribution
def test_each_error_is_attributed_to_its_request_ordinal_operation_and_relation(monkeypatch, capsys, tmp_path):
    # ordinals count every request: 1 = GetWebServiceInformation, 2 = root probe, 3 = first real listing, ...
    fake = StrayEws(TREE, 2, [IdError("00/Elsewhere/X", "TIMEOUT", "timeout"), IdError("03/Srv/Hist", "INVALID_REFERENCE", "invalid reference")])
    code, _ = run(monkeypatch, capsys, tmp_path, fake)
    recs = load(tmp_path)["records"]
    assert code == 3 and len(recs) == 2
    by_id = {r["id"]: r for r in recs}
    t, h = by_id["00/Elsewhere/X"], by_id["03/Srv/Hist"]
    assert (t["ordinal"], t["operation"], t["code"], t["relation"], t["phase"]) == (3, "GetContainerItems", "TIMEOUT", "00:unrelated", "listing")
    assert (h["ordinal"], h["code"], h["relation"]) == (3, "INVALID_REFERENCE", "03:child_of_requested")
    assert t["batch_size"] == 1
    # the ordinal really is the request number: the 3rd call recorded by the fake is that listing
    assert fake.calls[2][0] == "GetContainerItems" and fake.calls[0][0] == "GetWebServiceInformation"


def test_persistent_timeout_of_a_requested_container_and_its_retry_get_their_own_ordinals(monkeypatch, capsys, tmp_path):
    fake = FakeEws(TREE, timeouts={"00/Srv/Top": 5})
    run(monkeypatch, capsys, tmp_path, fake)
    recs = [r for r in load(tmp_path)["records"] if r["id"] == "00/Srv/Top"]
    assert [(r["phase"], r["relation"], r["code"]) for r in recs] == [("listing", "requested_id", "TIMEOUT"), ("retry", "requested_id", "TIMEOUT")]
    first, retry = recs
    assert retry["ordinal"] > first["ordinal"] and retry["batch_size"] == 1
    assert "00/Srv/Top" in fake.calls[first["ordinal"] - 1][1]
    assert fake.calls[retry["ordinal"] - 1][1] == ("00/Srv/Top",)


def test_whole_request_timeout_is_attributed_to_the_failed_request(monkeypatch, capsys, tmp_path):
    fake = FakeEws(TREE, whole_timeouts=1)
    run(monkeypatch, capsys, tmp_path, fake)
    recs = [r for r in load(tmp_path)["records"] if r["phase"] == "listing"]
    assert recs and {r["code"] for r in recs} == {"TIMEOUT"} and len({r["ordinal"] for r in recs}) == 1
    assert len(fake.calls[recs[0]["ordinal"] - 1][1]) > 1  # the multi-id request that timed out as a whole


def test_getitems_errors_are_recorded_but_not_counted_or_blocking(monkeypatch, capsys, tmp_path):
    class ItemErr(FakeEws):
        def get_items(self, ids, more_data_ref=None):
            res = super().get_items(ids, more_data_ref)
            return EwsResult(res.items, (IdError(ids[0], "INVALID_ID", "invalid id"),), None)
    code, text = run(monkeypatch, capsys, tmp_path, ItemErr(TREE))
    recs = [r for r in load(tmp_path)["records"] if r["operation"] == "GetItems"]
    assert recs and all(r["relation"] == "requested_id" and r["phase"] == "items" for r in recs)
    assert code == 0 and "error results by code: none" in text  # existing counting and completeness are untouched


def test_the_measured_shape_is_recorded_exactly(monkeypatch, capsys, tmp_path):
    code, _ = run(monkeypatch, capsys, tmp_path, LiveShapedEws(live_shaped_tree()))
    doc = load(tmp_path)
    assert code == 3
    s = doc["summary"]
    assert s["by_code"] == {"TIMEOUT": 68, "INVALID_REFERENCE": 24}
    assert s["by_relation"] == {"00:unrelated": 68, "03:child_of_requested": 24}
    assert {r["ordinal"] for r in doc["records"]} == {3}


# ----------------------------------------------------------------------------- separation and unchanged rules
def test_diagnostics_change_nothing_else(monkeypatch, capsys, tmp_path):
    (tmp_path / "on").mkdir(); (tmp_path / "off").mkdir()
    ca, _ = run(monkeypatch, capsys, tmp_path / "on", LiveShapedEws(live_shaped_tree()))
    cb, _ = run(monkeypatch, capsys, tmp_path / "off", LiveShapedEws(live_shaped_tree()), diagnose=False)
    sa = json.loads((tmp_path / "on" / "inv.json").read_text())
    sb = json.loads((tmp_path / "off" / "inv.json").read_text())
    assert ca == cb == 3 and sa["content_hash"] == sb["content_hash"] and sa["complete"] is False
    kinds = {(i["kind"], i["code"]): i["count"] for i in sa["blocking_issues"]}
    assert kinds[("error_code", "TIMEOUT")] == 68 and kinds[("error_code", "INVALID_REFERENCE")] == 24
    assert set(sa) == set(InventorySnapshot.from_mapping(sa).to_mapping())  # still a valid inventory/1.0 snapshot, no extra keys
    assert not (tmp_path / "off" / "d").exists()  # opt-in: no flag, no file


def test_no_extra_requests_are_sent_and_the_allowlist_is_untouched(monkeypatch, capsys, tmp_path):
    on, off = LiveShapedEws(live_shaped_tree()), LiveShapedEws(live_shaped_tree())
    (tmp_path / "x").mkdir()
    run(monkeypatch, capsys, tmp_path, on)
    run(monkeypatch, capsys, tmp_path / "x", off, diagnose=False)
    assert on.calls == off.calls and {c[0] for c in on.calls} <= {"GetWebServiceInformation", "GetContainerItems", "GetItems"}


def test_diagnose_out_must_differ_from_out(monkeypatch, capsys, tmp_path):
    _env(monkeypatch)
    p = tmp_path / "same.json"
    assert cli.main(["discover", "--out", str(p), "--diagnose-out", str(p)]) == 2
    assert "must differ" in capsys.readouterr().err and not p.exists()


def test_file_is_still_written_when_the_run_stops_early(monkeypatch, capsys, tmp_path):
    class Denied(StrayEws):
        def get_container_items(self, ids, more_data_ref=None):
            if len(self.ops("GetContainerItems")) == 2:
                self.calls.append(("GetContainerItems", tuple(ids), more_data_ref))
                raise AuthenticationFailed("denied")
            return super().get_container_items(ids, more_data_ref)
    code, _ = run(monkeypatch, capsys, tmp_path, Denied(TREE, 99, []))
    assert code == 1 and load(tmp_path)["format"] == diag.FORMAT


# ----------------------------------------------------------------------------- redaction
def test_nothing_sensitive_is_printed_but_the_file_holds_the_real_ids(monkeypatch, capsys, tmp_path):
    code, text = run(monkeypatch, capsys, tmp_path, LiveShapedEws(live_shaped_tree()))
    assert "diagnostics: 92 error record(s) written" in text
    assert "diagnostic errors by relation (prefix_relation): 00_unrelated=68, 03_child_of_requested=24" in text
    assert not any(s in text for s in SENSITIVE) and str(tmp_path) not in text
    raw = (tmp_path / "d" / "diag.json").read_text()
    assert "00/Elsewhere/Node0" in raw and "03/Srv/Trend0" in raw and load(tmp_path)["sensitive"] is True
    assert "Elsewhere" not in (tmp_path / "inv.json").read_text()  # the snapshot never carries error ids


# ----------------------------------------------------------------------------- permissions and atomicity
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_file_is_0600_even_over_a_loose_existing_file_and_leaves_no_temp(monkeypatch, capsys, tmp_path):
    target = tmp_path / "d" / "diag.json"
    target.parent.mkdir()
    target.write_text("old")
    os.chmod(target, 0o644)
    run(monkeypatch, capsys, tmp_path, StrayEws(TREE, 2, [IdError("00/Zzz/Q", "TIMEOUT")]))
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert sorted(p.name for p in target.parent.iterdir()) == ["diag.json"]


def test_failed_write_keeps_the_previous_file_and_removes_the_temp(monkeypatch, tmp_path):
    target = tmp_path / "diag.json"
    target.write_text("previous")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        diag.write_private_json({"a": 1}, target)
    assert target.read_text() == "previous" and [p.name for p in tmp_path.iterdir()] == ["diag.json"]


def test_temp_file_is_created_0600_before_any_content_is_written(monkeypatch, tmp_path):
    modes = []
    real = os.open
    monkeypatch.setattr(os, "open", lambda p, f, m=0o777, **k: (modes.append(m), real(p, f, m, **k))[1])
    diag.write_private_json({"a": 1}, tmp_path / "x.json")
    assert modes == [0o600]


def test_record_cap_is_counted_not_silent():
    r = diag.DiagnosticRecorder()
    for i in range(diag.MAX_RECORDS + 3):
        r.add(diag.ErrorRecord(1, "GetItems", "items", f"id{i}", "TIMEOUT", "requested_id", 1, ""))
    assert len(r.records) == diag.MAX_RECORDS and r.as_document()["records_dropped"] == 3
