"""Recovery of the history item(s) a discovery request listed but did not keep. SYNTHETIC ledger and SOAP-shaped replies only:
no real ids, no EBO, no Core, no network."""
from __future__ import annotations

import hashlib
import json
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from connectors.ebo_ews import __main__ as cli
from connectors.ebo_ews import history_recover as hr
from connectors.ebo_ews import ops_probe
from connectors.ebo_ews.client import (AuthenticationFailed, EwsSchemaMismatch, EwsTimeout, EwsTransportError, ZeepEwsClient)
from connectors.ebo_ews.config import EboConfig
from connectors.ebo_ews.diagnostics import FORMAT as DIAG_FORMAT

CONTAINERS = [f"00/Synth/Plant/Folder{n}" for n in range(1, 6)]
HIST = "03/Synth/Plant/Folder3/TrendLog"
VALUE = "01/Synth/Plant/Folder3/Temp"
REPO = Path(__file__).resolve().parents[2]
CONFIG = EboConfig(base_url="https://ebo.example.test", user="u", password="p")
SECRETS = [*CONTAINERS, HIST, VALUE, "Trend Log Name"]


def diag(tmp: Path, **row) -> Path:
    base = {"ordinal": 12, "operation": "GetContainerItems", "requested_ids": CONTAINERS, "continuation_page": False, "outcome": "ok",
            "seconds": 0.1, "items_returned": 3, "items_by_prefix": {"00": 2, "03": 1}, "errors_returned": 1,
            "errors_by_code": {"INVALID_REFERENCE": 1}, "errors_for_requested_ids": 0, "more_data_ref_present": False}
    base.update(row)
    other = {**base, "ordinal": 3, "requested_ids": ["00/Synth/Other"]}
    doc = {"format": DIAG_FORMAT, "generated_at": "2026-12-14T00:00:00Z", "note": "n", "sensitive": True, "records": [
        {"id": "03/Synth/Plant/Folder3/Dangling", "code": "INVALID_REFERENCE", "ordinal": 12, "operation": "GetContainerItems", "phase": "listing",
         "relation": "03:child_of_requested", "pattern": "invalid_reference", "batch_size": 5}],
        "records_dropped": 0, "requests": [other, base], "requests_dropped": 0, "summary": {}}
    p = tmp / "diag.json"
    p.write_text(json.dumps(doc))
    return p


def reply(history=True):
    folder3 = {"Id": CONTAINERS[2], "Name": "Folder3", "Type": "folder", "Items": {
        "ContainerItems": {"ContainerItem": [{"Id": "00/Synth/Plant/Folder3/Sub", "Name": "Sub", "Type": "folder"}]},
        "ValueItems": {"ValueItem": [{"Id": VALUE, "Name": "Temp", "Type": "float", "Unit": "degF"}]},
        "HistoryItems": {"HistoryItem": [{"Id": HIST, "Name": "Trend Log Name", "Type": "float", "Unit": "degF", "ValueItemId": VALUE}] if history else []}}}
    others = [{"Id": c, "Name": "x", "Type": "folder", "Items": None} for c in CONTAINERS if c != CONTAINERS[2]]
    return {"GetContainerItemsItems": {"ContainerItem": [folder3, *others]},
            "GetContainerItemsErrorResults": {"ErrorResult": [{"Id": "03/Synth/Plant/Folder3/Dangling", "Message": "INVALID_REFERENCE"}]},
            "GetContainerItemsStatus": {"MoreDataAvailable": False}}


class Fake:
    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def get_container_items_raw(self, ids):
        self.calls.append(list(ids))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


# ----------------------------------------------------------------------------- planning from the ledger
def test_the_plan_takes_exactly_the_ledger_containers(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    assert plan.container_ids == tuple(CONTAINERS) and plan.expected_history_items == 1 and plan.ordinal == 12
    assert "00/Synth" not in repr(plan)                                          # repr never shows an id


@pytest.mark.parametrize("change", [
    {"operation": "GetItems"}, {"continuation_page": True}, {"requested_ids": []}, {"requested_ids": CONTAINERS + ["00/Synth/Six"]},
    {"requested_ids": [CONTAINERS[0], CONTAINERS[0]]}, {"requested_ids": ["01/Synth/NotAContainer"]},
    {"items_by_prefix": {"00": 3}}, {"items_by_prefix": {}}])
def test_the_plan_refuses_anything_it_would_have_to_guess(tmp_path, change):
    with pytest.raises(hr.RecoveryError):
        hr.plan_from_ledger(diag(tmp_path, **change), 12)


def test_missing_ordinal_and_unreadable_files_are_refused(tmp_path):
    with pytest.raises(hr.RecoveryError):
        hr.plan_from_ledger(diag(tmp_path), 99)
    bad = tmp_path / "bad.json"
    bad.write_text("{nope")
    for p in (bad, tmp_path / "absent.json"):
        with pytest.raises(hr.RecoveryError):
            hr.plan_from_ledger(p, 12)


def test_planning_never_changes_the_evidence_file(tmp_path):
    p = diag(tmp_path)
    before = hashlib.sha256(p.read_bytes()).hexdigest()
    hr.plan_from_ledger(p, 12)
    assert hashlib.sha256(p.read_bytes()).hexdigest() == before


# ----------------------------------------------------------------------------- extraction
def test_extraction_keeps_only_history_item_fields_and_the_parent_position(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    ex = hr.extract(reply(), plan)
    (item,) = ex.items
    assert (item.parent_position, item.id, item.type, item.unit, item.value_item_id) == (3, HIST, "float", "degF", VALUE)
    assert ex.containers_returned == 5 and ex.errors_by_code == {"INVALID_REFERENCE": 1} and ex.more_data_ref_present is False
    assert hr.extract(reply(history=False), plan).items == ()
    assert hr.extract({}, plan).items == ()


def test_a_history_item_in_an_unrequested_container_has_no_parent_position_and_missing_fields_stay_none(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    raw = {"GetContainerItemsItems": {"ContainerItem": {"Id": "00/Synth/Elsewhere", "Items": {"HistoryItems": {"HistoryItem": {"Id": "03/Synth/X", "Unit": "None"}}}}}}
    (item,) = hr.extract(raw, plan).items
    assert item.parent_position is None and item.unit is None and item.value_item_id is None and item.name is None


def test_a_history_item_without_an_id_is_a_shape_error(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    with pytest.raises(hr.WireShapeError):
        hr.extract({"GetContainerItemsItems": {"ContainerItem": [{"Id": CONTAINERS[0], "Items": {"HistoryItems": {"HistoryItem": [{"Name": "n"}]}}}]}}, plan)


# ----------------------------------------------------------------------------- the single read
def test_one_request_with_exactly_the_planned_ids_and_no_other_data_kept(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    fake = Fake(reply())
    out = hr.run_recovery(fake, plan)
    assert out.outcome == "ok" and fake.calls == [CONTAINERS] and out.attempts == 1


def test_retry_only_after_one_timeout_and_never_after_other_failures(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    pauses = []
    fake = Fake(EwsTimeout("t"), reply())
    assert hr.run_recovery(fake, plan, sleep=pauses.append).outcome == "ok" and len(fake.calls) == 2 and pauses == [5.0]
    fake = Fake(EwsTimeout("t"), EwsTimeout("t"))
    assert hr.run_recovery(fake, plan, sleep=lambda s: None).outcome == "request_timeout" and len(fake.calls) == 2
    for exc, name in ((AuthenticationFailed("a"), "auth_failed"), (EwsSchemaMismatch("s"), "request_not_buildable"),
                      (EwsTransportError("h"), "client_error_ewstransporterror")):
        fake = Fake(exc, reply())
        assert hr.run_recovery(fake, plan).outcome == name and len(fake.calls) == 1


def test_an_oversized_or_malformed_reply_is_reported_not_parsed(tmp_path):
    plan = hr.plan_from_ledger(diag(tmp_path), 12)
    big = {"x": "a" * (hr.MAX_RESPONSE_BYTES + 10)}
    assert hr.run_recovery(Fake(big), plan).outcome == "response_too_large"
    bad = {"GetContainerItemsItems": {"ContainerItem": [{"Id": CONTAINERS[0], "Items": {"HistoryItems": {"HistoryItem": [{"Name": "n"}]}}}]}}
    assert hr.run_recovery(Fake(bad), plan).outcome == "response_shape_unexpected"


# ----------------------------------------------------------------------------- output file
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    return tmp_path


def test_the_result_file_is_new_atomic_private_and_holds_only_the_recovered_identity(env):
    plan = hr.plan_from_ledger(diag(env), 12)
    out = env / "local_out" / "history_item_recovery.json"
    hr.write_recovery(plan, hr.run_recovery(Fake(reply()), plan), out, origin="lab_restored_backup")
    assert sys.platform == "win32" or stat.S_IMODE(out.stat().st_mode) == 0o600   # POSIX modes do not exist on Windows
    assert [p.name for p in (env / "local_out").iterdir()] == [out.name]            # no temp file left behind
    doc = json.loads(out.read_text())
    assert doc["sensitive"] is True and doc["evidence_origin"] == "lab_restored_backup" and doc["source_ledger_ordinal"] == 12
    assert doc["history_items"] == [{"parent_position": 3, "id": HIST, "name": "Trend Log Name", "type": "float", "unit": "degF", "value_item_id": VALUE}]
    assert doc["counts"]["history_items_found"] == 1 and doc["counts"]["with_value_item_id"] == 1
    text = out.read_text()
    assert "Temp" not in text.replace(VALUE, "") and CONTAINERS[0] not in text and "Dangling" not in text   # no ValueItem or container data kept
    with pytest.raises(hr.RecoveryError):
        hr.write_recovery(plan, hr.run_recovery(Fake(reply()), plan), out, origin="lab_restored_backup")      # never replaced
    with pytest.raises(ops_probe.OpsProbeError):
        hr.write_recovery(plan, hr.run_recovery(Fake(reply()), plan), env / "elsewhere.json", origin="lab_restored_backup")


def test_a_failed_run_still_writes_an_outcome_record_without_items(env):
    plan = hr.plan_from_ledger(diag(env), 12)
    out = env / "local_out" / "r.json"
    hr.write_recovery(plan, hr.run_recovery(Fake(EwsSchemaMismatch("s")), plan), out, origin="lab_restored_backup")
    doc = json.loads(out.read_text())
    assert doc["history_items"] == [] and doc["counts"]["outcome"] == "request_not_buildable"


# ----------------------------------------------------------------------------- CLI: redaction, dry run, no network
def test_dry_run_reads_only_the_ledger_and_prints_no_ids(env, capsys, monkeypatch):
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: pytest.fail("configuration must not be read")))
    assert cli.main(["recover-history", "--diag-in", str(diag(env)), "--ordinal", "12"]) == 0
    out = capsys.readouterr().out
    assert "5 container(s)" in out and "DRY RUN" in out and "GetHistory is never called" in out
    assert not any(s in out for s in SECRETS)
    assert not list((env / "local_out").iterdir())


def test_execute_needs_origin_wsdl_and_a_new_output_file(env, capsys):
    base = ["recover-history", "--diag-in", str(diag(env)), "--ordinal", "12", "--execute"]
    assert cli.main(base) == 2
    wsdl = env / "w.wsdl"
    wsdl.write_text("x")
    out = env / "local_out" / "o.json"
    assert cli.main(base + ["--origin", "lab_restored_backup", "--wsdl-file", str(wsdl), "--out", str(env / "elsewhere.json")]) == 2
    out.write_text("existing")
    assert cli.main(base + ["--origin", "lab_restored_backup", "--wsdl-file", str(wsdl), "--out", str(out)]) == 2
    assert out.read_text() == "existing"
    capsys.readouterr()


def test_execute_path_uses_the_saved_wsdl_prints_counts_only_and_never_calls_history(env, capsys, monkeypatch):
    wsdl = env / "w.wsdl"
    wsdl.write_text("x")
    seen = {}

    class FakeClient(Fake):
        def __init__(self, config, **kw):
            super().__init__(reply())
            seen.update(kw)

    monkeypatch.setattr(cli, "ZeepEwsClient", FakeClient)
    monkeypatch.setattr(cli.EboConfig, "from_env", classmethod(lambda cls, *a, **k: CONFIG))
    out = env / "local_out" / "rec.json"
    assert cli.main(["recover-history", "--diag-in", str(diag(env)), "--ordinal", "12", "--execute", "--origin", "lab_restored_backup",
                     "--wsdl-file", str(wsdl), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert seen == {"wsdl_file": wsdl} and "history_items_found=1" in printed and not any(s in printed for s in SECRETS)
    assert sys.platform == "win32" or stat.S_IMODE(out.stat().st_mode) == 0o600   # POSIX modes do not exist on Windows


def test_no_network_during_planning_extraction_and_the_fake_run(env, monkeypatch):
    requests = pytest.importorskip("requests")   # only this test patches requests; the module itself needs no HTTP library
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    for name in ("create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, boom)
    monkeypatch.setattr(requests.Session, "send", boom)
    plan = hr.plan_from_ledger(diag(env), 12)
    assert hr.run_recovery(Fake(reply()), plan).outcome == "ok"


def test_the_real_client_path_sends_only_get_container_items_through_its_allowlist(env):
    calls = []
    client = ZeepEwsClient(CONFIG, invoker=lambda op, payload: calls.append((op, payload)) or reply())
    plan = hr.plan_from_ledger(diag(env), 12)
    assert hr.run_recovery(client, plan).outcome == "ok"
    assert calls == [("GetContainerItems", {"ids": CONTAINERS, "more_data_ref": None})]


def test_the_module_imports_no_http_soap_or_core_code():
    code = ("import sys, connectors.ebo_ews.history_recover; "
            "print([m for m in ('requests','zeep','urllib3','httpx','psycopg','psycopg2','app') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, env={"PYTHONPATH": str(REPO), "PATH": ""})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
