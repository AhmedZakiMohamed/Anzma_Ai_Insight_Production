"""History-only probe mode (`ops-probe --history-from-recovery`). Synthetic recovery files and fakes only: no EBO, no Core, no network."""
from __future__ import annotations

import json
import stat
import sys
from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import history_recover as hr
from connectors.ebo_ews import ops_probe
from connectors.ebo_ews import ops_request as rq
from connectors.ebo_ews import wire
from connectors.ebo_ews.client import OperationNotAllowed, ZeepEwsClient
from connectors.ebo_ews.config import EboConfig
from tests.unit.test_ebo_history_recover import CONTAINERS, HIST, Fake, diag, reply

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
CONFIG = EboConfig(base_url="https://ebo.example.test", user="u", password="p")
ORIGIN = "lab_restored_backup"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    return tmp_path


def recovery(env, name="rec.json", origin=ORIGIN, script=None):
    plan = hr.plan_from_ledger(diag(env), 12)
    out = env / "local_out" / name
    hr.write_recovery(plan, hr.run_recovery(Fake(*(script or [reply()])), plan), out, origin=origin)
    return out


# ----------------------------------------------------------------------------- request construction
def test_the_history_only_request_is_one_get_history_with_a_one_hour_utc_window():
    (req,) = rq.build_history_request(HIST, NOW)
    assert req.operation == "GetHistory" and req.ids == (HIST,)
    assert req.window_end == NOW - timedelta(minutes=5) and req.window_end - req.window_start == timedelta(hours=1)
    assert req.window_start.utcoffset() == timedelta(0)
    kw = wire.request_kwargs(req)
    assert kw == {"version": "1.2", "GetHistoryParameter": {"Id": HIST},
                  "GetHistoryFilter": {"TimeFrom": NOW - timedelta(minutes=65), "TimeTo": NOW - timedelta(minutes=5)}}
    with pytest.raises(rq.RequestInvalid):
        rq.build_history_request(HIST, NOW.replace(tzinfo=None))
    local = datetime(2026, 12, 14, 14, 0, 0, tzinfo=timezone(timedelta(hours=2)))                    # an offset is converted to UTC
    assert rq.build_history_request(HIST, local)[0].window_end == NOW - timedelta(minutes=5)


def test_the_combined_builder_is_unchanged():
    reqs = rq.build_requests(tuple(f"01/Synth/P{i}" for i in range(5)), "03/Synth/H", NOW)
    assert [r.operation for r in reqs] == ["GetValues", "GetHistory"] and reqs[1].window_end - reqs[1].window_start == timedelta(hours=1)


# ----------------------------------------------------------------------------- reading the recovery file
def test_the_recovered_id_is_read_back_and_checked(env):
    f = recovery(env)
    assert hr.load_recovered_history_id(f, ORIGIN) == HIST
    assert hr.load_recovered_history_id(f) == HIST
    with pytest.raises(hr.RecoveryError):
        hr.load_recovered_history_id(f, "live_customer_site")                                          # lab and live never cross


def test_a_bad_recovery_file_is_refused(env, tmp_path):
    good = recovery(env)
    doc = json.loads(good.read_text())

    def variant(name, mutate):
        d = json.loads(json.dumps(doc))
        mutate(d)
        p = env / name
        p.write_text(json.dumps(d))
        return p

    cases = [variant("a.json", lambda d: d.update(format="other")),
             variant("b.json", lambda d: d["counts"].update(outcome="request_timeout")),
             variant("c.json", lambda d: d.update(history_items=[])),
             variant("d.json", lambda d: d.update(history_items=d["history_items"] * 2)),
             variant("e.json", lambda d: d["history_items"][0].update(id="01/Synth/NotHistory")),
             variant("f.json", lambda d: d["history_items"][0].update(id=None))]
    for p in cases:
        with pytest.raises(hr.RecoveryError):
            hr.load_recovered_history_id(p)
    junk = env / "junk.json"
    junk.write_text("{nope")
    link = env / "link.json"
    bad = [junk, env / "absent.json"]
    try:
        link.symlink_to(good)
        bad.append(link)
    except OSError:  # Windows without the symlink privilege: the junk and absent cases still run
        if sys.platform != "win32":
            raise   # on Linux a failing symlink is a real problem, never skip it silently
    for p in bad:
        with pytest.raises(hr.RecoveryError):
            hr.load_recovered_history_id(p)


# ----------------------------------------------------------------------------- CLI
def test_dry_run_builds_the_single_request_and_prints_no_id(env, capsys, monkeypatch):
    f = recovery(env)
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: pytest.fail("configuration must not be read")))
    before = f.read_bytes()
    assert cli.main(["ops-probe", "--history-from-recovery", str(f), "--origin", ORIGIN]) == 0
    out = capsys.readouterr().out
    assert "1 read operation(s): GetHistory" in out and "at most 2 SOAP request(s)" in out and "DRY RUN" in out
    assert HIST not in out and not any(c in out for c in CONTAINERS)
    assert f.read_bytes() == before and sorted(p.name for p in (env / "local_out").iterdir()) == ["rec.json"]


def test_history_only_cannot_be_combined_with_value_mode_or_a_wrong_origin(env, capsys):
    f = recovery(env)
    base = ["ops-probe", "--history-from-recovery", str(f)]
    for extra in (["--inventory", "x.json"], ["--value-index", "1"], ["--history-index", "1"], ["--list"], ["--diag-in", "d.json"],
                  ["--origin", "live_customer_site"]):
        assert cli.main(base + extra) == 2
    assert cli.main(["ops-probe"]) == 2                                                               # neither mode
    capsys.readouterr()


def test_execute_sends_one_history_request_through_a_history_only_client(env, monkeypatch, capsys):
    f = recovery(env)
    wsdl = env / "w.wsdl"
    wsdl.write_text("x")
    seen = {}

    class FakeClient:
        def __init__(self, config, **kw):
            seen.update(kw)

    sent = {}

    def fake_run(client, requests, **kw):
        sent["requests"] = requests
        return [{"request_ordinal": 1, "operation": "GetHistory", "attempt": 1, "outcome": "ok", "seconds": 0.1, "response_bytes": 10,
                 "id_count": 1, "raw_response": {"GetHistoryHistoryRecords": {"ValueItemId": "x", "List": None}}}]

    monkeypatch.setattr(cli, "ZeepEwsClient", FakeClient)
    monkeypatch.setattr(ops_probe, "run_ops_probe", fake_run)
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: CONFIG))
    out = env / "local_out" / "probe_history_1.json"
    args = ["ops-probe", "--history-from-recovery", str(f), "--origin", ORIGIN, "--out", str(out), "--wsdl-file", str(wsdl), "--execute"]
    assert cli.main(args) == 0
    assert seen == {"extra_operations": frozenset({"GetHistory"}), "wsdl_file": wsdl}
    (req,) = sent["requests"]
    assert req.operation == "GetHistory" and req.ids == (HIST,)
    assert sys.platform == "win32" or stat.S_IMODE(out.stat().st_mode) == 0o600  # POSIX file modes
    assert HIST not in capsys.readouterr().out


def test_execute_still_needs_out_origin_and_the_saved_wsdl(env, capsys):
    f = recovery(env)
    assert cli.main(["ops-probe", "--history-from-recovery", str(f), "--origin", ORIGIN, "--execute"]) == 2
    assert "--wsdl-file" in capsys.readouterr().err


def test_a_history_only_client_cannot_send_get_values():
    c = ZeepEwsClient(CONFIG, invoker=lambda op, payload: {}, extra_operations=frozenset({"GetHistory"}))
    with pytest.raises(OperationNotAllowed):
        c.read_raw(rq.OpsRequest("GetValues", ids=tuple(f"01/Synth/P{i}" for i in range(5))))
    with pytest.raises(OperationNotAllowed):
        c.read_raw(rq.OpsRequest("GetAlarmEvents", window_start=NOW, window_end=NOW))
