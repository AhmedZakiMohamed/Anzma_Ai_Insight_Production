"""Operational probe code: request construction/validation, client gating, executor budgets and stop conditions.
Fake clients only: nothing here contacts EBO, and no SOAP shape of the three operations is assumed or asserted."""
from __future__ import annotations

import os
import json
import stat
from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import ops_probe as op
from connectors.ebo_ews import ops_request as rq
from connectors.ebo_ews.client import (ALLOWED_OPERATIONS, FORBIDDEN_OPERATIONS, VERIFIED_PHASE2_SHAPES, AuthenticationFailed,
                                       EwsSchemaMismatch, EwsTimeout, EwsTransportError, OperationNotAllowed, ZeepEwsClient)
from tests.fixtures.ebo_ews.synthetic import snapshot
from connectors.ebo_ews.config import EboConfig

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
AF = rq.AlarmFilter(types=("synthetic-type",))   # synthetic: the real filter values are Ahmed Zaki's decision
VALUES = tuple(f"01/Synth/Plant/Asset{n}/P" for n in range(1, 6))


# ----------------------------------------------------------------------------- request construction and validation
def test_requests_follow_the_plan_budgets():
    reqs = rq.build_requests(VALUES, "03/Synth/Plant/Asset7/Trend", NOW, AF)
    assert [r.operation for r in reqs] == ["GetValues", "GetHistory", "GetAlarmEvents"]
    values, history, alarms = reqs
    assert len(values.ids) == 5 and values.window_start is None
    assert history.window_end == NOW - timedelta(minutes=5) and history.window_end - history.window_start == timedelta(hours=1)
    assert history.max_rows == 100 and len(history.ids) == 1
    assert alarms.window_end == NOW and alarms.window_end - alarms.window_start == timedelta(hours=24) and not alarms.ids
    assert rq.MAX_SOAP_REQUESTS == 6 and rq.MAX_HTTP_EXCHANGES == 7 and rq.REQUEST_TIMEOUT_SECONDS == 30.0
    assert rq.RETRY_PAUSE_SECONDS == 5.0 and rq.MAX_RESPONSE_BYTES == 2 * 1024 * 1024


def test_history_is_skipped_without_a_candidate():
    assert [r.operation for r in rq.build_requests(VALUES, None, NOW, AF)] == ["GetValues", "GetAlarmEvents"]


@pytest.mark.parametrize("bad", [
    [rq.OpsRequest("SetValues", ids=VALUES)],
    [rq.OpsRequest("GetAlarmHistory")],
    [rq.OpsRequest("GetValues", ids=VALUES[:4])],
    [rq.OpsRequest("GetValues", ids=VALUES + ("x",))],
    [rq.OpsRequest("GetValues", ids=VALUES[:4] + (VALUES[0],))],
    [rq.OpsRequest("GetValues", ids=VALUES), rq.OpsRequest("GetValues", ids=VALUES)],
    [rq.OpsRequest("GetHistory", ids=("a", "b"), window_start=NOW - timedelta(hours=1), window_end=NOW)],
    [rq.OpsRequest("GetHistory", ids=("a",), window_start=NOW - timedelta(hours=2), window_end=NOW)],
    [rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=25), window_end=NOW)],
    [rq.OpsRequest("GetAlarmEvents", ids=("a",), window_start=NOW - timedelta(hours=1), window_end=NOW)],
    [rq.OpsRequest("GetAlarmEvents", window_start=datetime(2026, 12, 5), window_end=NOW)],
    [rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=1), window_end=NOW, max_rows=101)],
    [],
])
def test_invalid_requests_are_refused(bad):
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests(bad)


# ----------------------------------------------------------------------------- client gating (no transport reached)
CONFIG = EboConfig(base_url="https://ebo.example.test", user="synthetic-user", password="synthetic-secret")


def client(**kw):
    return ZeepEwsClient(CONFIG, **kw)


def test_default_client_still_refuses_the_three_operations():
    sent = []
    c = ZeepEwsClient(CONFIG, invoker=lambda o, p: sent.append(o))
    for operation in sorted(rq.PHASE2_READ_OPERATIONS):
        with pytest.raises(OperationNotAllowed):
            c._send(operation, {})
    with pytest.raises(OperationNotAllowed):
        c.read_raw(rq.OpsRequest("GetValues", ids=VALUES))
    assert sent == []
    assert ALLOWED_OPERATIONS == {"GetWebServiceInformation", "GetContainerItems", "GetItems", "GetEnums"}


def test_only_the_three_read_operations_can_be_enabled():
    for extra in (FORBIDDEN_OPERATIONS, {"GetAlarmHistory"}, {"GetValues", "SetValues"}, {"Nonsense"}):
        with pytest.raises(OperationNotAllowed):
            client(extra_operations=frozenset(extra))
    c = ZeepEwsClient(CONFIG, invoker=lambda o, p: {"ok": True}, extra_operations=rq.PHASE2_READ_OPERATIONS)
    for forbidden in sorted(FORBIDDEN_OPERATIONS | {"GetAlarmHistory"}):
        with pytest.raises(OperationNotAllowed):
            c._send(forbidden, {})


def test_the_gate_names_exactly_the_three_verified_operations():
    assert VERIFIED_PHASE2_SHAPES == rq.PHASE2_READ_OPERATIONS


def test_enabled_operations_are_refused_before_any_wsdl_or_network_when_the_gate_is_closed(monkeypatch):
    pytest.importorskip("requests")   # the real transport is imported before the gate is reached
    monkeypatch.setattr("connectors.ebo_ews.client.VERIFIED_PHASE2_SHAPES", frozenset())   # closing the gate again
    c = client(extra_operations=rq.PHASE2_READ_OPERATIONS)
    monkeypatch.setattr(ZeepEwsClient, "_zeep_service", lambda self: pytest.fail("the WSDL must not be loaded for an unverified shape"))
    for operation in sorted(rq.PHASE2_READ_OPERATIONS):
        with pytest.raises(EwsSchemaMismatch):
            c.read_raw(rq.OpsRequest(operation, ids=VALUES) if operation == "GetValues" else rq.build_requests(VALUES, "03/x", NOW, AF)[1 if operation == "GetHistory" else 2])


def test_the_gate_error_is_a_schema_mismatch_with_a_fixed_text(monkeypatch):
    pytest.importorskip("requests")   # the real transport is imported before the gate is reached
    monkeypatch.setattr("connectors.ebo_ews.client.VERIFIED_PHASE2_SHAPES", frozenset())
    c = client(extra_operations=rq.PHASE2_READ_OPERATIONS)
    with pytest.raises(EwsSchemaMismatch) as info:
        c._invoke_zeep("GetValues", {"ops_request": rq.OpsRequest("GetValues", ids=VALUES)})
    assert "not verified" in str(info.value) and "01/Synth" not in str(info.value)


# ----------------------------------------------------------------------------- executor
class Fake:
    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def read_raw(self, request):
        self.calls.append(request.operation)
        step = self.script.pop(0) if self.script else {"echo": request.operation}
        if isinstance(step, Exception):
            raise step
        return step


def run(fake, reqs=None):
    pauses = []
    rows = op.run_ops_probe(fake, reqs or rq.build_requests(VALUES, "03/x", NOW, AF), sleep=pauses.append, clock=lambda: 0.0)
    return rows, pauses


def test_clean_run_sends_one_request_per_operation_sequentially():
    rows, pauses = run(Fake())
    assert [r["operation"] for r in rows] == ["GetValues", "GetHistory", "GetAlarmEvents"] and {r["outcome"] for r in rows} == {"ok"}
    assert pauses == [] and [r["request_ordinal"] for r in rows] == [1, 2, 3]


def test_one_timeout_is_retried_once_after_a_pause_then_continues():
    fake = Fake(EwsTimeout("t"))
    rows, pauses = run(fake)
    assert fake.calls == ["GetValues", "GetValues", "GetHistory", "GetAlarmEvents"] and pauses == [rq.RETRY_PAUSE_SECONDS]
    assert [r["outcome"] for r in rows] == ["request_timeout", "ok", "ok", "ok"]


def test_second_timeout_stops_the_run():
    fake = Fake(EwsTimeout("t"), EwsTimeout("t"))
    rows, _ = run(fake)
    assert fake.calls == ["GetValues", "GetValues"] and rows[-1]["outcome"] == "request_timeout"


@pytest.mark.parametrize("error,outcome", [(AuthenticationFailed("a"), "auth_failed"), (EwsTransportError("f"), "client_error_ewstransporterror"),
                                          (EwsSchemaMismatch("s"), "request_not_buildable")])
def test_stop_conditions_abort_without_retry(error, outcome):
    fake = Fake(error)
    rows, pauses = run(fake)
    assert len(fake.calls) == 1 and rows[0]["outcome"] == outcome and pauses == []


def test_oversized_response_stops_the_run_and_is_not_stored():
    rows, _ = run(Fake({"blob": "x" * (rq.MAX_RESPONSE_BYTES + 1)}))
    assert len(rows) == 1 and rows[0]["outcome"] == "response_too_large" and "raw_response" not in rows[0]


def test_budget_never_exceeds_six_requests():
    fake = Fake(*[EwsTimeout("t"), {"a": 1}] * 3)
    rows, _ = run(fake)
    assert len(fake.calls) <= rq.MAX_SOAP_REQUESTS and len(rows) == 6


def test_invalid_requests_never_reach_the_client():
    fake = Fake()
    with pytest.raises(rq.RequestInvalid):
        op.run_ops_probe(fake, [rq.OpsRequest("SetValues", ids=VALUES)])
    assert fake.calls == []


# ----------------------------------------------------------------------------- selection, local-only output
def test_select_probe_ids_enforces_the_plan():
    snap = snapshot()
    pts = list(snap.points)
    # indexes 0 (float, unit), 1 (integer, unit), 2 (boolean), 3 (float, unit), 4 (float) : five different assets
    ids, history = op.select_probe_ids(pts, [0, 1, 2, 3, 4], 7)
    assert len(ids) == 5 and history == "03/Synth/Plant/Asset7/Trend"
    assert op.select_probe_ids(pts, [0, 1, 2, 3, 4], None)[1] is None
    for bad in ([0, 1, 2, 3], [0, 1, 2, 3, 3], [0, 1, 2, 3, 99], [0, 3, 4, 6, 1]):   # few / duplicate / outside / no boolean
        with pytest.raises(op.OpsProbeError):
            op.select_probe_ids(pts, bad, None)
    with pytest.raises(op.OpsProbeError):
        op.select_probe_ids(pts, [0, 1, 2, 3, 4], 0)                                   # not a 03/ history item
    with pytest.raises(op.OpsProbeError):
        op.select_probe_ids(pts, [0, 1, 2, 3, 4], None, timeout_ids=["00/Synth/Plant/Asset1"])  # below a timed-out container


def test_candidates_show_types_not_ids():
    text = "\n".join(op.describe_candidates(list(snapshot().points), []))
    assert "float, unit" in text and "boolean, no unit" in text and "Synth" not in text


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_results_are_written_only_under_local_out_with_0600(tmp_path):
    base = tmp_path / "local_out"
    rows, _ = run(Fake())
    out = base / "ops.json"
    op.ensure_local_out(out, base)
    with pytest.raises(op.OpsProbeError):
        op.ensure_local_out(tmp_path / "elsewhere.json", base)
    with pytest.raises(op.OpsProbeError):
        op.ensure_local_out(base / ".." / "x.json", base)
    import connectors.ebo_ews.ops_probe as mod
    old = mod.LOCAL_OUT
    mod.LOCAL_OUT = base
    try:
        op.write_results(rows, out, origin="lab_restored_backup")
    finally:
        mod.LOCAL_OUT = old
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    doc = json.loads(out.read_text())
    assert doc["sensitive"] is True and doc["evidence_origin"] == "lab_restored_backup" and len(doc["results"]) == 3


def test_real_local_out_is_gitignored():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run(["git", "check-ignore", "-q", str(op.LOCAL_OUT / "x.json")], cwd=root)
    assert done.returncode == 0


def test_cli_dry_run_sends_nothing_and_execute_needs_flags(tmp_path, capsys, monkeypatch):
    from connectors.ebo_ews import __main__ as cli
    from connectors.ebo_ews.client import ZeepEwsClient as Z
    monkeypatch.setattr(Z, "_send", lambda *a, **k: pytest.fail("no request may be sent"))
    inv = tmp_path / "inv.json"
    inv.write_text(json.dumps(snapshot().to_mapping()))
    assert cli.main(["ops-probe", "--inventory", str(inv), "--value-index", "0", "--value-index", "1", "--value-index", "2",
                     "--value-index", "3", "--value-index", "4", "--history-index", "7"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "Synth" not in out
    assert cli.main(["ops-probe", "--inventory", str(inv), "--value-index", "0"]) == 2       # wrong count: configuration error
    assert cli.main(["ops-probe", "--inventory", str(inv), "--value-index", "0", "--value-index", "1", "--value-index", "2",
                     "--value-index", "3", "--value-index", "4", "--execute"]) == 2          # missing --out/--origin
    assert cli.main(["ops-probe", "--inventory", str(inv), "--list"]) == 0
    assert "Synth" not in capsys.readouterr().out


def test_cli_mapping_commands_print_counts_not_ids(tmp_path, capsys):
    from connectors.ebo_ews import __main__ as cli
    from tests.fixtures.ebo_ews.synthetic import mapping_doc
    snap = snapshot()
    inv, mp = tmp_path / "inv.json", tmp_path / "map.json"
    inv.write_text(json.dumps(snap.to_mapping()))
    mp.write_text(json.dumps(mapping_doc(snap)))
    assert cli.main(["mapping-check", "--mapping", str(mp), "--inventory", str(inv)]) == 0
    out = capsys.readouterr().out
    assert "NOT approved" in out and "0 problem(s)" in out and "Synth" not in out
    assert cli.main(["mapping-gaps", "--mapping", str(mp), "--inventory", str(inv)]) == 0
    out = capsys.readouterr().out
    assert "numeric_points_unmapped: 4" in out and "Synth" not in out
    mp.write_text("{}")
    assert cli.main(["mapping-check", "--mapping", str(mp), "--inventory", str(inv)]) == 2


def test_without_an_explicit_alarm_filter_no_alarm_request_exists_and_an_empty_filter_is_refused():
    assert [r.operation for r in rq.build_requests(VALUES, "03/x", NOW)] == ["GetValues", "GetHistory"]
    for empty in (None, rq.AlarmFilter()):
        bad = rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=1), window_end=NOW, alarm_filter=empty)
        with pytest.raises(rq.RequestInvalid):
            rq.validate_requests([bad])
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests([rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=1), window_end=NOW,
                                            alarm_filter=rq.AlarmFilter(priority_from=5, priority_to=1))])
