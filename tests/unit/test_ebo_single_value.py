"""Single-point GetValues probe (`ops-probe --single-value-index`): one request, one id, nothing else.
SYNTHETIC inventory and fakes only: no EBO, no Core, no network."""
from __future__ import annotations

import os
import json
import stat
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import ops_probe as op
from connectors.ebo_ews import ops_request as rq
from connectors.ebo_ews import wire
from connectors.ebo_ews.client import OperationNotAllowed, ZeepEwsClient
from connectors.ebo_ews.config import EboConfig
from tests.fixtures.ebo_ews.synthetic import POINT_ROWS, snapshot

ORIGIN = "lab_restored_backup"
CONFIG = EboConfig(base_url="https://ebo.example.test", user="u", password="p")
ONE = "01/Synth/Plant/Asset1/Temp"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(op, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    inv = tmp_path / "inv.json"
    inv.write_text(json.dumps(snapshot().to_mapping()))
    return tmp_path, inv


# ----------------------------------------------------------------------------- request construction
def test_the_single_request_is_one_get_values_with_one_id_and_no_window():
    (req,) = rq.build_single_value_request(ONE)
    assert req.operation == "GetValues" and req.ids == (ONE,) and req.window_start is None and req.single
    assert wire.request_kwargs(req) == {"version": "1.2", "GetValuesIds": {"Id": [ONE]}}


@pytest.mark.parametrize("bad", ["", "x" * 1025])
def test_an_unusable_id_is_refused(bad):
    with pytest.raises(rq.RequestInvalid):
        rq.build_single_value_request(bad)


def test_the_five_id_rule_of_the_normal_probe_is_unchanged():
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests([rq.OpsRequest("GetValues", ids=(ONE,))])                       # one id without the single flag
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests([rq.OpsRequest("GetValues", ids=(ONE, "01/b"), single=True)])   # two ids with it
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests([rq.OpsRequest("GetValues", ids=())])
    rq.validate_requests([rq.OpsRequest("GetValues", ids=tuple(f"01/Synth/P{i}" for i in range(5)))])


def test_the_single_flag_does_not_allow_a_window_or_another_operation():
    with pytest.raises(rq.RequestInvalid):
        rq.validate_requests([rq.OpsRequest("GetValues", ids=(ONE,), single=True, window_start=datetime(2026, 1, 1, tzinfo=timezone.utc))])
    with pytest.raises(rq.RequestInvalid):                                                   # the history rule ignores the flag
        rq.validate_requests([rq.OpsRequest("GetHistory", ids=("03/x",), single=True)])


# ----------------------------------------------------------------------------- index selection
def pts(*ids):
    return [SimpleNamespace(external_id=i) for i in ids]


def test_selection_takes_one_value_item_by_index():
    p = pts("00/A", "01/B", "11/C", "03/D")
    assert op.select_single_value_id(p, 1) == "01/B" and op.select_single_value_id(p, 2) == "11/C"
    for bad in (0, 3, -1, 4, True, None, "1", 1.0):
        with pytest.raises(op.OpsProbeError):
            op.select_single_value_id(p, bad)


def test_selection_refuses_a_point_below_a_container_that_timed_out():
    p = pts("11/P/Folder/Point", "11/P/Other/Point")
    with pytest.raises(op.OpsProbeError):
        op.select_single_value_id(p, 0, ["00/P/Folder"])
    assert op.select_single_value_id(p, 1, ["00/P/Folder"]) == "11/P/Other/Point"


# ----------------------------------------------------------------------------- CLI
def test_dry_run_builds_one_request_prints_no_id_and_writes_nothing(env, capsys, monkeypatch):
    tmp, inv = env
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: pytest.fail("configuration must not be read")))
    monkeypatch.setattr(ZeepEwsClient, "_send", lambda *a, **k: pytest.fail("no request may be sent"))
    assert cli.main(["ops-probe", "--inventory", str(inv), "--single-value-index", "0"]) == 0
    out = capsys.readouterr().out
    assert "1 read operation(s): GetValues; at most 2 SOAP request(s)" in out and "DRY RUN" in out
    assert "Synth" not in out and ONE not in out
    assert list((tmp / "local_out").iterdir()) == []


def test_single_mode_refuses_other_modes_a_missing_inventory_and_bad_indexes(env, capsys):
    _, inv = env
    base = ["ops-probe", "--single-value-index", "0"]
    assert cli.main(base) == 2                                                               # inventory required
    for extra in (["--value-index", "1"], ["--history-index", "7"], ["--list"], ["--history-from-recovery", "x.json"]):
        assert cli.main(base + ["--inventory", str(inv)] + extra) == 2
    for idx in ("-1", str(len(POINT_ROWS)), "999"):
        assert cli.main(["ops-probe", "--inventory", str(inv), "--single-value-index", idx]) == 2
    capsys.readouterr()


def test_execute_needs_out_origin_and_the_saved_wsdl(env, capsys):
    _, inv = env
    assert cli.main(["ops-probe", "--inventory", str(inv), "--single-value-index", "0", "--execute"]) == 2
    assert "--wsdl-file" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_execute_sends_one_request_through_a_get_values_only_client(env, monkeypatch, capsys):
    tmp, inv = env
    wsdl = tmp / "w.wsdl"
    wsdl.write_text("x")
    seen, sent = {}, {}

    class FakeClient:
        def __init__(self, config, **kw):
            seen.update(kw)

    def fake_run(client, requests, **kw):
        sent["requests"] = requests
        return [{"request_ordinal": 1, "operation": "GetValues", "attempt": 1, "outcome": "ok", "seconds": 0.1, "response_bytes": 10,
                 "id_count": 1, "request_ids": [ONE], "raw_response": {"GetValuesItems": {"ValueItem": []}}}]

    monkeypatch.setattr(cli, "ZeepEwsClient", FakeClient)
    monkeypatch.setattr(op, "run_ops_probe", fake_run)
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: CONFIG))
    out = tmp / "local_out" / "probe_values_2.json"
    args = ["ops-probe", "--inventory", str(inv), "--single-value-index", "0", "--origin", ORIGIN, "--out", str(out),
            "--wsdl-file", str(wsdl), "--execute"]
    assert cli.main(args) == 0
    assert seen == {"extra_operations": frozenset({"GetValues"}), "wsdl_file": wsdl}
    (req,) = sent["requests"]
    assert req.operation == "GetValues" and req.ids == (ONE,) and len(sent["requests"]) == 1
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert ONE not in capsys.readouterr().out


def test_a_get_values_only_client_cannot_send_anything_else():
    c = ZeepEwsClient(CONFIG, invoker=lambda op_, payload: {}, extra_operations=frozenset({"GetValues"}))
    t = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    from datetime import timedelta
    with pytest.raises(OperationNotAllowed):
        c.read_raw(rq.OpsRequest("GetHistory", ids=("03/x",), window_start=t, window_end=t + timedelta(hours=1)))
    with pytest.raises(OperationNotAllowed):
        c.read_raw(rq.OpsRequest("GetAlarmEvents", window_start=t, window_end=t))
