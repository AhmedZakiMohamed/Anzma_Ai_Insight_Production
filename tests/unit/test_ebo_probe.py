"""Capped read-only probe subcommand. Synthetic fixtures; a fake client, no live requests."""
from __future__ import annotations

import json
import os
import stat

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import probe as pr
from connectors.ebo_ews.client import (ALLOWED_OPERATIONS, AuthenticationFailed, EwsResult, EwsTimeout, IdError, EwsItem)
from connectors.ebo_ews.diagnostics import DiagnosticRecorder, ErrorRecord, write_private_json
from tests.unit.test_ebo_ews import PASSWORD, _env

SENS = ("Srv", "Elsewhere", "Zone", "Plant", "host.example", PASSWORD)


def diag_file(tmp_path, n_timeout=4, n_invalid=3):
    rec = DiagnosticRecorder()
    for k in range(n_timeout):
        rec.add(ErrorRecord(4, "GetContainerItems", "listing", f"00/Elsewhere{k}", "TIMEOUT", "00:unrelated", 5, "timeout"))
    for k in range(n_invalid):
        rec.add(ErrorRecord(12, "GetContainerItems", "listing", f"03/Srv/Zone/Plant/Trend{k}", "INVALID_REFERENCE", "03:child_of_requested", 5, "invalid reference"))
    path = tmp_path / "diag.json"
    write_private_json(rec.as_document(), path)
    return path


class FakeClient:
    def __init__(self, behaviour=None):
        self.calls, self.behaviour = [], behaviour or (lambda ids, n: EwsResult((EwsItem("00/x/c", "c", "folder"),), (), None))

    def get_container_items(self, ids, more_data_ref=None):
        self.calls.append((tuple(ids), more_data_ref))
        return self.behaviour(list(ids), len(self.calls))


def run(monkeypatch, capsys, tmp_path, client, *probe_args, extra=()):
    _env(monkeypatch)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda config, **kw: client)
    (tmp_path / "w.wsdl").write_text("x")
    (tmp_path / "out" / "probe.json").unlink(missing_ok=True)   # a fresh output name per run: an existing file is refused (see test_ebo_probe_trace)
    code = cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe-out", str(tmp_path / "out" / "probe.json"),
                     "--wsdl-file", str(tmp_path / "w.wsdl"), *extra,
                     *[a for p in probe_args for a in ("--probe", p)]])
    shown = capsys.readouterr()
    return code, shown.out + shown.err


def result(tmp_path):
    return json.loads((tmp_path / "out" / "probe.json").read_text())["results"]


# ------------------------------------------------------------------ selection and caps
def test_list_shows_index_ranges_without_ids_and_needs_no_connection(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    for k in ("EBO_BASE_URL", "EBO_USER", "EBO_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--list"]) == 0
    text = capsys.readouterr().out
    assert "ordinal 4 TIMEOUT: record index 0-3 (4)" in text and "ordinal 12 INVALID_REFERENCE: record index 4-6 (3)" in text
    assert not any(s in text for s in SENS)


def test_dry_run_sends_nothing_and_prints_no_ids(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda c: pytest.fail("dry run must not build a client"))
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe", "0:id", "--probe", "4:parent", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "2 probe(s), at most 4" in text and not any(s in text for s in SENS)


def test_more_than_three_probes_is_refused(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    code, text = run(monkeypatch, capsys, tmp_path, FakeClient(), "0:id", "1:id", "2:id", "3:id")
    assert code == 2 and "at most 3" in text and not (tmp_path / "out").exists()


@pytest.mark.parametrize("spec,msg", [("9:id", "outside"), ("x:id", "INDEX:id"), ("0:self", "INDEX:id"), ("4:id", "container"), ("0:id,0:id", "INDEX")])
def test_bad_selections_are_refused_without_a_request(monkeypatch, capsys, tmp_path, spec, msg):
    diag_file(tmp_path)
    client = FakeClient()
    code, text = run(monkeypatch, capsys, tmp_path, client, spec)
    assert code == 2 and msg in text and client.calls == [] and not any(s in text for s in SENS)


def test_duplicate_targets_and_parentless_ids_are_refused(tmp_path):
    recs = pr.load_records(diag_file(tmp_path))
    with pytest.raises(pr.ProbeError, match="same id"):
        pr.build_plan(recs, ["0:id", "0:id"])
    with pytest.raises(pr.ProbeError, match="same id"):
        pr.build_plan(recs, ["4:parent", "5:parent"])  # same parent container
    with pytest.raises(pr.ProbeError, match="no parent"):
        pr.build_plan(recs, ["0:parent"])  # top-level id has no parent


def test_input_file_must_be_a_diagnostics_file(monkeypatch, capsys, tmp_path):
    (tmp_path / "diag.json").write_text(json.dumps({"format": "other", "records": []}))
    code, text = run(monkeypatch, capsys, tmp_path, FakeClient(), "0:id")
    assert code == 2 and "not an ebo-ews error diagnostics file" in text
    (tmp_path / "diag.json").write_text("{nope")
    assert run(monkeypatch, capsys, tmp_path, FakeClient(), "0:id")[0] == 2


# ------------------------------------------------------------------ what is sent
def test_a_probe_is_one_get_container_items_for_one_derived_id_and_no_paging(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: EwsResult((EwsItem("00/x/c"),), (), "more-ref"))  # server offers more: still not followed
    code, text = run(monkeypatch, capsys, tmp_path, client, "0:id", "4:parent")
    assert code == 0 and client.calls == [(("00/Elsewhere0",), None), (("00/Srv/Zone/Plant",), None)]
    r = result(tmp_path)
    assert [x["outcome"] for x in r] == ["ok_with_items", "ok_with_items"] and r[0]["more_data_ref_present"] is True
    assert [x["request_ordinal"] for x in r] == [1, 2] and r[1]["mode"] == "parent" and r[1]["source_code"] == "INVALID_REFERENCE"
    assert "probe: 2 request(s) sent" in text and "ok_with_items=2" in text


def test_only_the_read_only_allowlist_exists_on_the_client_path():
    assert ALLOWED_OPERATIONS == {"GetWebServiceInformation", "GetContainerItems", "GetItems", "GetEnums"}
    src = open(pr.__file__).read()
    assert src.count("get_container_items(") == 1 and "get_items(" not in src and "get_enums" not in src


def test_timeout_is_retried_once_then_stops_and_other_outcomes_are_not_retried(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: EwsResult((), (IdError(ids[0], "TIMEOUT", "timeout"),), None))
    code, _ = run(monkeypatch, capsys, tmp_path, client, "0:id")
    assert [x["outcome"] for x in result(tmp_path)] == ["error_timeout", "error_timeout"] and len(client.calls) == 2
    client2 = FakeClient(lambda ids, n: EwsResult((), (IdError(ids[0], "INVALID_ID", "invalid id"),), None))
    run(monkeypatch, capsys, tmp_path, client2, "0:id")
    assert len(client2.calls) == 1 and result(tmp_path)[0]["outcome"] == "error_invalid_id"


def test_total_requests_never_exceed_six(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: (_ for _ in ()).throw(EwsTimeout("t")))
    run(monkeypatch, capsys, tmp_path, client, "0:id", "1:id", "2:id")
    assert len(client.calls) == 6 == pr.MAX_REQUESTS
    assert {x["outcome"] for x in result(tmp_path)} == {"request_timeout"}


def test_authentication_failure_stops_everything_and_is_not_retried(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: (_ for _ in ()).throw(AuthenticationFailed("no")))
    code, _ = run(monkeypatch, capsys, tmp_path, client, "0:id", "1:id")
    assert code == 1 and len(client.calls) == 1 and result(tmp_path)[0]["outcome"] == "auth_failed"


def test_stray_errors_and_child_listings_are_classified(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: EwsResult((EwsItem("11/a/b"), EwsItem("03/a/b")), (IdError("00/Other1", "TIMEOUT"), IdError(ids[0] + "/kid", "INVALID_REFERENCE")), None))
    run(monkeypatch, capsys, tmp_path, client, "0:id")
    r = result(tmp_path)[0]
    assert r["outcome"] == "ok_with_items" and r["items_by_prefix"] == {"11": 1, "03": 1} and r["stray_errors"] == 2
    assert {e["relation"] for e in r["errors"]} == {"other", "child_of_requested"}


def test_request_delay_is_applied_between_requests():
    sleeps = []
    plans = [pr.ProbePlan(0, "id", "00/a", 1, "TIMEOUT"), pr.ProbePlan(1, "id", "00/b", 1, "TIMEOUT")]
    pr.run_probes(FakeClient(), plans, request_delay=0.5, sleep=sleeps.append)
    assert sleeps == [0.5]


# ------------------------------------------------------------------ redaction, permissions, separation
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_nothing_sensitive_is_printed_and_the_result_file_is_0600(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    client = FakeClient(lambda ids, n: EwsResult((EwsItem("00/Srv/kid"),), (IdError("00/ElsewhereZ", "TIMEOUT", "timeout"),), None))
    code, text = run(monkeypatch, capsys, tmp_path, client, "0:id", "4:parent")
    assert code == 0 and not any(s in text for s in SENS) and str(tmp_path) not in text
    out = tmp_path / "out" / "probe.json"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and "Elsewhere0" in out.read_text()
    assert json.loads(out.read_text())["sensitive"] is True


def test_result_file_is_atomic_and_must_differ_from_the_input(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    _env(monkeypatch)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda c: FakeClient())
    p = str(tmp_path / "diag.json")
    assert cli.main(["probe", "--diag-in", p, "--probe-out", p, "--probe", "0:id"]) == 2
    assert "must differ" in capsys.readouterr().err
    assert json.loads((tmp_path / "diag.json").read_text())["format"] == "ebo-ews-error-diagnostics/1"  # untouched
    assert sorted(x.name for x in tmp_path.iterdir()) == ["diag.json"]


def test_live_probe_requires_an_output_file(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    _env(monkeypatch)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda c: pytest.fail("no client without an output file"))
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe", "0:id"]) == 2
    assert "--probe-out" in capsys.readouterr().err
