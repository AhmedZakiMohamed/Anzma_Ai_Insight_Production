"""ORDINAL@POSITION probe selection from the request ledger. Fake client only."""
from __future__ import annotations

import os
import json
import stat

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import probe as pr
from connectors.ebo_ews.client import EwsItem, EwsResult
from connectors.ebo_ews.diagnostics import DiagnosticRecorder, ErrorRecord, write_private_json
from tests.unit.test_ebo_ews import PASSWORD, _env
from tests.unit.test_ebo_probe import FakeClient, SENS

IDS = [f"00/Srv/Member{k}" for k in range(1, 6)]


def diag(tmp_path, ledger=True):
    rec = DiagnosticRecorder()
    rec.add(ErrorRecord(4, "GetContainerItems", "listing", "00/Elsewhere1", "TIMEOUT", "00:unrelated", 5, "timeout"))
    rec.add(ErrorRecord(12, "GetContainerItems", "listing", "03/Srv/Zone/Plant/Trend1", "INVALID_REFERENCE", "03:child_of_requested", 5, "invalid reference"))
    if ledger:
        rec.add_request({"ordinal": 1, "operation": "GetWebServiceInformation", "requested_ids": [], "continuation_page": False})
        rec.add_request({"ordinal": 3, "operation": "GetContainerItems", "requested_ids": ["00/Srv"], "continuation_page": False, "errors_returned": 0})
        rec.add_request({"ordinal": 4, "operation": "GetContainerItems", "requested_ids": IDS, "continuation_page": False, "errors_returned": 68})
        rec.add_request({"ordinal": 5, "operation": "GetContainerItems", "requested_ids": ["00/Srv/Later", "00/Srv/Next"], "continuation_page": True, "errors_returned": 0})
        rec.add_request({"ordinal": 6, "operation": "GetItems", "requested_ids": ["11/Srv/Member1/P"], "continuation_page": False, "errors_returned": 0})
        rec.add_request({"ordinal": 7, "operation": "GetContainerItems", "requested_ids": ["03/Srv/odd"], "continuation_page": False, "errors_returned": 1})
    write_private_json(rec.as_document(), tmp_path / "diag.json")
    return pr.load_document(tmp_path / "diag.json")


def test_member_selection_picks_the_requested_id_by_position(tmp_path):
    records, ledger = diag(tmp_path)
    plans = pr.build_plan(records, ["4@1", "4@5", "4@3"], ledger)
    assert [p.request_id for p in plans] == [IDS[0], IDS[4], IDS[2]]
    assert all((p.mode, p.source_code, p.source_ordinal, p.index) == ("id", "LEDGER", 4, -1) for p in plans)
    assert [p.selector for p in plans] == ["4@1", "4@5", "4@3"]


@pytest.mark.parametrize("spec,msg", [("4@6", "outside"), ("4@0", "INDEX"), ("4@x", "INDEX"), ("99@1", "no request ledger row"),
                                      ("1@1", "not a first-page GetContainerItems"), ("5@1", "not a first-page GetContainerItems"),
                                      ("6@1", "not a first-page GetContainerItems"), ("7@1", "only container")])
def test_bad_ledger_selections_are_refused_without_naming_ids(tmp_path, spec, msg):
    records, ledger = diag(tmp_path)
    with pytest.raises(pr.ProbeError, match=msg) as e:
        pr.build_plan(records, [spec], ledger)
    assert not any(s in str(e.value) for s in SENS + ("Member", "Later"))


def test_ledger_selection_needs_a_ledger(tmp_path):
    records, ledger = diag(tmp_path, ledger=False)
    assert ledger == []
    with pytest.raises(pr.ProbeError, match="no request ledger row"):
        pr.build_plan(records, ["4@1"], ledger)


def test_the_cap_of_three_counts_both_kinds_of_selector_and_duplicates_are_refused(tmp_path):
    records, ledger = diag(tmp_path)
    with pytest.raises(pr.ProbeError, match="at most 3"):
        pr.build_plan(records, ["4@1", "4@2", "4@3", "0:id"], ledger)
    with pytest.raises(pr.ProbeError, match="same id"):
        pr.build_plan(records, ["4@1", "4@1"], ledger)
    assert len(pr.build_plan(records, ["4@1", "0:id", "1:parent"], ledger)) == 3  # mixed forms still fit the cap


def test_old_selectors_still_work(tmp_path):
    records, ledger = diag(tmp_path)
    p = pr.build_plan(records, ["0:id"], ledger)[0]
    assert (p.request_id, p.source_code, p.selector) == ("00/Elsewhere1", "TIMEOUT", "0:id")


def test_malformed_ledger_is_refused(tmp_path):
    doc = {"format": "ebo-ews-error-diagnostics/1", "records": [], "requests": [{"ordinal": "x", "requested_ids": []}]}
    (tmp_path / "bad.json").write_text(json.dumps(doc))
    with pytest.raises(pr.ProbeError, match="request ledger"):
        pr.load_document(tmp_path / "bad.json")


def test_list_shows_only_counts_for_ledger_rows_that_carried_errors(monkeypatch, capsys, tmp_path):
    diag(tmp_path)
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--list"]) == 0
    text = capsys.readouterr().out
    assert "ledger ordinal 4: 5 requested id(s) (positions 1-5), 68 error(s) returned" in text
    assert "ledger ordinal 3" not in text and "ledger ordinal 5" not in text  # no errors / continuation page
    assert not any(s in text for s in SENS + ("Member",))


def run(monkeypatch, capsys, tmp_path, client, *specs):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda c, **kw: client)
    (tmp_path / "w.wsdl").write_text("x")
    (tmp_path / "out.json").unlink(missing_ok=True)          # a fresh output name per run: an existing file is refused (see test_ebo_probe_trace)
    code = cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe-out", str(tmp_path / "out.json"), "--wsdl-file", str(tmp_path / "w.wsdl"),
                     *[a for s in specs for a in ("--probe", s)]])
    shown = capsys.readouterr()
    return code, shown.out + shown.err


def test_dry_run_with_ledger_selectors_sends_nothing_and_prints_no_ids(monkeypatch, capsys, tmp_path):
    diag(tmp_path)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda c: pytest.fail("dry run must not build a client"))
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe", "4@1", "--probe", "4@5", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "ledger request member, position 1" in text and "position 5" in text and "at most 4" in text
    assert not any(s in text for s in SENS + ("Member",))


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_live_flow_sends_one_container_request_per_member_and_keeps_every_safety_rule(monkeypatch, capsys, tmp_path):
    diag(tmp_path)
    client = FakeClient(lambda ids, n: EwsResult((EwsItem("00/x"),), (), "more"))
    code, text = run(monkeypatch, capsys, tmp_path, client, "4@1", "4@5", "4@3")
    assert code == 0 and client.calls == [((IDS[0],), None), ((IDS[4],), None), ((IDS[2],), None)]  # one id each, no paging
    out = tmp_path / "out.json"
    results = json.loads(out.read_text())["results"]
    assert [r["selector"] for r in results] == ["4@1", "4@5", "4@3"] and {r["source_code"] for r in results} == {"LEDGER"}
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and not any(s in text for s in SENS + ("Member",))
    assert "probe: 3 request(s) sent" in text


def test_timeout_retry_rule_and_request_cap_are_unchanged_for_ledger_probes(monkeypatch, capsys, tmp_path):
    from connectors.ebo_ews.client import EwsTimeout
    diag(tmp_path)
    client = FakeClient(lambda ids, n: (_ for _ in ()).throw(EwsTimeout("t")))
    run(monkeypatch, capsys, tmp_path, client, "4@1", "4@5", "4@3")
    assert len(client.calls) == 6 == pr.MAX_REQUESTS
