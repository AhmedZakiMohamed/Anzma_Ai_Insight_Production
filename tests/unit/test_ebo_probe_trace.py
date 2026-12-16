"""`probe` command: saved WSDL required for a live run, existing output never overwritten, transport trace in result rows.
Fake clients only: no network, no EBO, no Core."""
from __future__ import annotations

import os
import json

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import probe as pr
from connectors.ebo_ews.client import EwsItem, EwsResult, EwsTimeout, IdError
from tests.unit.test_ebo_ews import _env
from tests.unit.test_ebo_probe import diag_file

EX1 = [{"n": 1, "seconds": 0.03, "outcome": "http_401", "digest_leg": False}, {"n": 2, "seconds": 0.08, "outcome": "http_200", "digest_leg": True}]


class TracedClient:
    def __init__(self, script):
        self.script, self.calls, self.pending = list(script), 0, []

    def get_container_items(self, ids, more_data_ref=None):
        self.calls += 1
        trace, outcome = self.script.pop(0)
        self.pending = trace
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def take_trace(self):
        out, self.pending = self.pending, []
        return out


def live(monkeypatch, tmp_path, client, *extra, out="probe_new.json"):
    _env(monkeypatch)
    diag_file(tmp_path)
    seen = {}
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda config, **kw: seen.update(kw) or client)
    code = cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe", "0:id", "--probe-out", str(tmp_path / out), *extra])
    return code, seen


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_live_probe_needs_the_saved_wsdl_and_never_builds_a_client_without_it(monkeypatch, capsys, tmp_path):
    code, seen = live(monkeypatch, tmp_path, TracedClient([]))
    assert code == 2 and "--wsdl-file" in capsys.readouterr().err and seen == {} and not (tmp_path / "probe_new.json").exists()
    code, _ = live(monkeypatch, tmp_path, TracedClient([]), "--wsdl-file", str(tmp_path / "absent.wsdl"))
    assert code == 2 and "regular file" in capsys.readouterr().err
    (tmp_path / "real.wsdl").write_text("x")
    (tmp_path / "link.wsdl").symlink_to(tmp_path / "real.wsdl")
    assert live(monkeypatch, tmp_path, TracedClient([]), "--wsdl-file", str(tmp_path / "link.wsdl"))[0] == 2


def test_the_saved_wsdl_is_passed_to_the_client(monkeypatch, tmp_path):
    (tmp_path / "w.wsdl").write_text("x")
    code, seen = live(monkeypatch, tmp_path, TracedClient([(EX1, EwsResult((EwsItem("00/x/c"),), (), None))]), "--wsdl-file", str(tmp_path / "w.wsdl"))
    assert code == 0 and seen == {"wsdl_file": tmp_path / "w.wsdl"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_an_existing_output_file_is_never_overwritten(monkeypatch, capsys, tmp_path):
    (tmp_path / "w.wsdl").write_text("x")
    old = tmp_path / "probe_old.json"
    old.write_text("EVIDENCE")
    code, seen = live(monkeypatch, tmp_path, TracedClient([]), "--wsdl-file", str(tmp_path / "w.wsdl"), out="probe_old.json")
    assert code == 2 and "already exists" in capsys.readouterr().err and old.read_text() == "EVIDENCE" and seen == {}
    (tmp_path / "ln.json").symlink_to(old)
    assert live(monkeypatch, tmp_path, TracedClient([]), "--wsdl-file", str(tmp_path / "w.wsdl"), out="ln.json")[0] == 2
    assert old.read_text() == "EVIDENCE"


def test_result_rows_carry_the_exchanges_and_timeout_phase(monkeypatch, tmp_path):
    (tmp_path / "w.wsdl").write_text("x")
    read = [{"n": 1, "seconds": 0.03, "outcome": "http_401", "digest_leg": False}, {"n": 2, "seconds": 30.0, "outcome": "read_timeout", "digest_leg": True}]
    conn = [{"n": 1, "seconds": 30.0, "outcome": "connect_timeout", "digest_leg": False}]
    client = TracedClient([(read, EwsTimeout("t", "read")), (conn, EwsTimeout("t", "connect"))])
    assert live(monkeypatch, tmp_path, client, "--wsdl-file", str(tmp_path / "w.wsdl"))[0] == 0
    rows = json.loads((tmp_path / "probe_new.json").read_text())["results"]
    assert [r["outcome"] for r in rows] == ["request_timeout"] * 2 and [r["timeout_phase"] for r in rows] == ["read", "connect"]
    assert rows[0]["http_exchanges"] == read and rows[1]["http_exchanges"] == conn      # each attempt keeps only its own exchanges


def test_an_ebo_reported_timeout_is_told_apart_from_a_transport_timeout(monkeypatch, tmp_path):
    """EBO answers HTTP 200 and reports TIMEOUT for the id (EBO itself could not reach the server): no timeout_phase, exchanges are 200."""
    (tmp_path / "w.wsdl").write_text("x")
    err = EwsResult((), (IdError("00/Elsewhere0", "TIMEOUT", "timeout"),), None)
    assert live(monkeypatch, tmp_path, TracedClient([(EX1, err), (EX1, err)]), "--wsdl-file", str(tmp_path / "w.wsdl"))[0] == 0
    rows = json.loads((tmp_path / "probe_new.json").read_text())["results"]
    assert [r["outcome"] for r in rows] == ["error_timeout", "error_timeout"] and all("timeout_phase" not in r for r in rows)
    assert rows[0]["http_exchanges"][1]["outcome"] == "http_200"


def test_clients_without_a_trace_still_work(monkeypatch, tmp_path):
    (tmp_path / "w.wsdl").write_text("x")

    class Bare:
        def get_container_items(self, ids, more_data_ref=None):
            return EwsResult((EwsItem("00/x/c"),), (), None)

    assert live(monkeypatch, tmp_path, Bare(), "--wsdl-file", str(tmp_path / "w.wsdl"))[0] == 0
    assert "http_exchanges" not in json.loads((tmp_path / "probe_new.json").read_text())["results"][0]


def test_dry_run_needs_neither_wsdl_nor_connection(monkeypatch, capsys, tmp_path):
    diag_file(tmp_path)
    monkeypatch.setattr(cli, "ZeepEwsClient", lambda *a, **k: pytest.fail("dry run must not build a client"))
    assert cli.main(["probe", "--diag-in", str(tmp_path / "diag.json"), "--probe", "0:id", "--dry-run"]) == 0
    assert pr.MAX_REQUESTS == 6
