"""T4.1 offline runner and `ops-process` CLI. Synthetic responses and mappings only; nothing contacts EBO or Core.
State tokens and rules are arbitrary test data, not EBO's vocabulary."""
from __future__ import annotations

import os
import json
import socket
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import mapping as sm
from connectors.ebo_ews import ops_probe
from connectors.ebo_ews import runner as rn
from tests.fixtures.ebo_ews.synthetic import SOURCE, approve, mapping_doc

T = datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc)
TEMP, POWER = "01/Synth/Plant/Asset1/Temp", "01/Synth/Plant/Asset4/Power"
ORIGIN, RETRIEVED = "lab_restored_backup", "2026-12-05T11:05:00Z"
REPO = Path(__file__).resolve().parents[2]


def doc(**kw):
    d = mapping_doc(**kw)
    d["points"][0]["quality_rules"] = {"0": "GOOD"}
    d["points"][1]["quality_rules"] = {"0": "GOOD"}
    return d


def put(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj, default=str), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Output base redirected into tmp_path so tests never write into the repo's local_out/."""
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    return tmp_path


def values_response():
    return {"GetValuesItems": {"ValueItem": [
        {"Id": TEMP, "State": 0, "Value": "68", "TimeStamp": T.isoformat()},
        {"Id": POWER, "State": 0, "Value": "1500", "TimeStamp": None},                 # no sample time -> dropped
        {"Id": "01/Synth/Plant/Asset9/Other", "State": 0, "Value": "1", "TimeStamp": T.isoformat()}]},
        "GetValuesErrorResults": {"ErrorResult": [{"Id": "01/Synth/Plant/Asset5/Bad", "Message": "TIMEOUT"}]}}


def history_response(unit="degF"):
    return {"GetHistoryResponseStatus": {"MoreDataAvailable": False, "TimeFrom": T.isoformat(), "TimeTo": (T + timedelta(hours=1)).isoformat()},
            "GetHistoryHistoryRecords": {"ValueItemId": TEMP, "Unit": unit, "Type": "Float", "List": {"HistoryRecord": [
                {"Value": "50", "State": 0, "TimeStamp": T.isoformat()}, {"Value": "52", "State": 0, "TimeStamp": None}]}}}


def files(env, response, mapping=None):
    return put(env / "response.json", response), put(env / "mapping.json", mapping if mapping is not None else approve(doc()))


def argv(op, resp, mp, *extra, origin=ORIGIN, source=SOURCE):
    return ["ops-process", "--operation", op, "--response", str(resp), "--mapping", str(mp), "--origin", origin,
            "--source-code", source, "--retrieved-at", RETRIEVED, *extra]


# ----------------------------------------------------------------------------- success paths
def test_get_values_dry_run_writes_nothing_and_prints_counts_only(env, capsys):
    resp, mp = files(env, values_response())
    assert cli.main(argv("GetValues", resp, mp, "--requested-id", TEMP)) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "read=3 mapped=1 batches=1" in out and "timestamp_unavailable=1" in out and "unmapped=1" in out
    assert TEMP not in out and POWER not in out and "timeout=1" in out
    assert not list((env / "local_out").iterdir())


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_get_values_write_produces_four_private_files_with_matching_hashes(env, capsys):
    resp, mp = files(env, values_response())
    out_dir = env / "local_out" / "run1"
    assert cli.main(argv("GetValues", resp, mp, "--write", "--out-dir", str(out_dir))) == 0
    assert sorted(p.name for p in out_dir.iterdir()) == sorted(rn.OUTPUT_NAMES)
    for p in out_dir.iterdir():
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert rn.verify_outputs(out_dir)
    batches = json.loads((out_dir / "batches.json").read_text())
    (batch,) = batches["batches"]
    assert batches["note"].startswith("NOT SENT") and batches["evidence_origin"] == ORIGIN
    assert batch["contract_version"] == "1.0" and batch["source"]["source_code"] == SOURCE and batch["delivery_mode"] == "LIVE"
    (rec,) = batch["records"]
    assert rec["metric_code"] == "temperature" and rec["unit"] == "C" and rec["value"] == pytest.approx(20.0)
    assert rec["observed_at"] == "2026-12-05T11:00:00Z" and rec["source_metadata"]["retrieved_at"] == "2026-12-05T11:05:00Z"
    records = json.loads((out_dir / "records.json").read_text())
    assert records["records"] == batch["records"] and records["dropped_by_reason"] == {"timestamp_unavailable": 1, "unmapped": 1}
    evidence = json.loads((out_dir / "evidence.json").read_text())["evidence"]
    assert not any("attest" in k or "coverage" in k for k in evidence) and evidence["batches_sent"] == 0
    run = json.loads((out_dir / "run.json").read_text())
    assert run["counts"] == {"read": 3, "mapped": 1, "batches": 1, "dropped": 2} and set(run["input_sha256"]) == {"response", "mapping"}
    (out_dir / "records.json").write_text("{}")                                                 # tampering is detected
    assert not rn.verify_outputs(out_dir)


def test_get_history_processing(env, capsys):
    resp, mp = files(env, history_response())
    out_dir = env / "local_out" / "h"
    assert cli.main(argv("GetHistory", resp, mp, "--requested-id", TEMP, "--write", "--out-dir", str(out_dir))) == 0
    (rec,) = json.loads((out_dir / "records.json").read_text())["records"]
    assert rec["value"] == pytest.approx(10.0) and rec["source_metadata"]["read_kind"] == "history"
    assert json.loads((out_dir / "batches.json").read_text())["batches"][0]["delivery_mode"] == "BACKFILL"
    assert json.loads((out_dir / "evidence.json").read_text())["evidence"]["all_pages_retrieved"] is True


def test_a_probe_result_file_is_accepted_when_it_holds_one_ok_row(env):
    probe = {"format": "ebo-ews-ops-probe-results/1", "results": [
        {"operation": "GetValues", "outcome": "ok", "raw_response": values_response()}, {"operation": "GetHistory", "outcome": "request_timeout"}]}
    resp, mp = files(env, probe)
    assert cli.main(argv("GetValues", resp, mp)) == 0
    assert cli.main(argv("GetHistory", resp, mp, "--requested-id", TEMP)) == 2               # no ok row for this operation


# ----------------------------------------------------------------------------- refusals
def test_alarm_events_are_disabled(env, capsys):
    resp, mp = files(env, {})
    assert cli.main(argv("GetAlarmEvents", resp, mp)) == 2
    assert "disabled in this phase" in capsys.readouterr().err


def test_history_needs_exactly_one_requested_id(env):
    resp, mp = files(env, history_response())
    assert cli.main(argv("GetHistory", resp, mp)) == 2
    assert cli.main(argv("GetHistory", resp, mp, "--requested-id", TEMP, "--requested-id", POWER)) == 2


def test_unapproved_changed_and_wrong_approver_mappings_are_rejected(env, capsys):
    draft = doc()
    changed = approve(doc())
    changed["points"][0]["quality_rules"]["0"] = "BAD"                                          # digest no longer matches the approval
    other = approve(doc())
    other["review"]["approved_by"] = "Someone Else"
    for mapping in (draft, changed, other):
        resp, mp = files(env, values_response(), mapping)
        assert cli.main(argv("GetValues", resp, mp)) == 2
        assert "refused" in capsys.readouterr().err
    resp, mp = files(env, values_response(), {"format": "nonsense"})
    assert cli.main(argv("GetValues", resp, mp)) == 2                                           # invalid mapping file


def test_lab_live_and_source_mismatches_are_rejected(env, capsys):
    resp, mp = files(env, values_response())
    assert cli.main(argv("GetValues", resp, mp, origin="live_customer_site")) == 2
    assert cli.main(argv("GetValues", resp, mp, source="EBO-SOME-LIVE")) == 2
    live_resp, live_mp = files(env, values_response(), approve(doc(origin="live_customer_site")))
    assert cli.main(argv("GetValues", live_resp, live_mp)) == 2                                 # live mapping, lab declaration
    assert cli.main(argv("GetValues", live_resp, live_mp, origin="live_customer_site")) == 0   # same mapping, own origin
    capsys.readouterr()


def test_origin_is_never_defaulted(env):
    resp, mp = files(env, values_response())
    with pytest.raises(SystemExit):
        cli.main(["ops-process", "--operation", "GetValues", "--response", str(resp), "--mapping", str(mp),
                  "--source-code", SOURCE, "--retrieved-at", RETRIEVED])


def test_retrieved_at_must_be_explicit_and_zoned(env):
    resp, mp = files(env, values_response())
    base = ["ops-process", "--operation", "GetValues", "--response", str(resp), "--mapping", str(mp), "--origin", ORIGIN, "--source-code", SOURCE]
    with pytest.raises(SystemExit):
        cli.main(base)
    assert cli.main(base + ["--retrieved-at", "2026-12-05T11:05:00"]) == 2                      # naive: a guess
    assert cli.main(base + ["--retrieved-at", "yesterday"]) == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_missing_invalid_oversized_and_symlinked_response_files(env, capsys):
    _, mp = files(env, values_response())
    assert cli.main(argv("GetValues", env / "absent.json", mp)) == 2
    bad = env / "bad.json"
    bad.write_text("{not json")
    assert cli.main(argv("GetValues", bad, mp)) == 2
    arr = put(env / "arr.json", [1, 2])
    assert cli.main(argv("GetValues", arr, mp)) == 2
    big = env / "big.json"
    big.write_text(" " * (rn.MAX_RESPONSE_BYTES + 1))
    assert cli.main(argv("GetValues", big, mp)) == 2
    link = env / "link.json"
    link.symlink_to(env / "mapping.json")
    assert cli.main(argv("GetValues", link, mp)) == 2
    malformed = put(env / "mal.json", {"GetValuesItems": {"ValueItem": [{"State": 0}]}})
    assert cli.main(argv("GetValues", malformed, mp)) == 2                                      # an item without an Id
    capsys.readouterr()


def test_output_directory_rules(env):
    resp, mp = files(env, values_response())
    assert cli.main(argv("GetValues", resp, mp, "--write")) == 2                                # --out-dir required
    assert cli.main(argv("GetValues", resp, mp, "--write", "--out-dir", str(env / "elsewhere"))) == 2   # outside local_out/
    out_dir = env / "local_out" / "r"
    assert cli.main(argv("GetValues", resp, mp, "--write", "--out-dir", str(out_dir))) == 0
    assert cli.main(argv("GetValues", resp, mp, "--write", "--out-dir", str(out_dir))) == 2     # a run is never replaced


# ----------------------------------------------------------------------------- offline proof
def test_no_network_access_happens_during_a_run(env, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    for name in ("socket", "create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, boom)
    resp, mp = files(env, values_response())
    assert cli.main(argv("GetValues", resp, mp, "--write", "--out-dir", str(env / "local_out" / "n"))) == 0


def test_the_runner_imports_no_http_soap_or_core_code():
    code = ("import sys, connectors.ebo_ews.runner; "
            "bad=[m for m in ('requests','zeep','urllib3','httpx','aiohttp','psycopg','psycopg2','app') if m in sys.modules]; "
            "print(bad)")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, env={"PYTHONPATH": str(REPO), "PATH": ""})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_probe_results_with_datetimes_can_be_written_and_read_back(env):
    """Regression: zeep returns datetime objects; the probe file writer must not crash after the requests were sent."""
    rows = [{"operation": "GetValues", "outcome": "ok", "raw_response": {"GetValuesItems": {"ValueItem": [
        {"Id": TEMP, "State": 0, "Value": "68", "TimeStamp": T}]}}}]
    out = env / "local_out" / "probe.json"
    ops_probe.write_results(rows, out, origin=ORIGIN)
    resp, mp = put(env / "r2.json", json.loads(out.read_text())), put(env / "m2.json", approve(doc()))
    assert cli.main(argv("GetValues", resp, mp)) == 0
