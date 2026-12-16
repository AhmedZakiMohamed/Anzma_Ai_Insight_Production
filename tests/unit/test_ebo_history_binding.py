"""Strict H -> V binding for GetHistory (history id 03/ -> ValueItemId 11/), pagination evidence and window evidence.
SYNTHETIC ids, files and replies only: no EBO, no Core, no network. State tokens and rules are arbitrary test data."""
from __future__ import annotations

import os
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from connectors.ebo_ews import history_recover as hr
from connectors.ebo_ews import mapping as sm
from connectors.ebo_ews import ops_probe
from connectors.ebo_ews import pipeline as pl
from connectors.ebo_ews import runner as rn
from tests.fixtures.ebo_ews.synthetic import SOURCE, approve, mapping_doc

T = datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc)
RETRIEVED = datetime(2026, 12, 5, 11, 5, 0, tzinfo=timezone.utc)
H, V = "03/Synth/Plant/Asset1/TrendLog", "11/Synth/Plant/Asset1/Temp"
H2, V2 = "03/Synth/Plant/Asset2/TrendLog", "11/Synth/Plant/Asset2/Temp"
ORIGIN, LIVE = "lab_restored_backup", "live_customer_site"
WINDOW = (T - timedelta(minutes=30), T + timedelta(minutes=30))
IDS = iter(f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 1000))
KW = dict(origin=ORIGIN, source_code=SOURCE, retrieved_at=RETRIEVED, sent_at=RETRIEVED, new_id=lambda: next(IDS))


def mapping_file(tmp: Path, origin=ORIGIN, source=SOURCE) -> Path:
    d = mapping_doc(origin=origin, source=source)
    d["points"][0]["point_external_id"] = V                       # the ACTUAL point is the 11/ item
    d["points"][0]["quality_rules"] = {"0": "GOOD"}
    d["points"][1]["point_external_id"] = V2                      # a second mapped point, to prove substitution is refused by the binding
    d["points"][1]["quality_rules"] = {"0": "GOOD"}
    d["points"][1]["source_unit"] = "W"
    p = tmp / "mapping.json"
    p.write_text(json.dumps(approve(d)))
    return p


def recovery_doc(h=H, v=V, origin=ORIGIN, **over):
    doc = {"format": hr.FORMAT, "sensitive": True, "evidence_origin": origin, "note": "n", "source_ledger_ordinal": 12,
           "counts": {"outcome": "ok"}, "history_items": [{"parent_position": 1, "id": h, "name": "n", "type": "double", "unit": None,
                                                           "value_item_id": v}]}
    doc.update(over)
    return doc


def write_recovery(tmp: Path, doc=None, name="recovery.json") -> tuple[Path, str]:
    p = tmp / name
    p.write_text(json.dumps(doc if doc is not None else recovery_doc()))
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def binding(tmp: Path, **kw) -> hr.HistoryBinding:
    p, sha = write_recovery(tmp)
    return hr.load_binding(p, origin=kw.get("origin", ORIGIN), source_code=kw.get("source_code", SOURCE), expected_sha256=kw.get("sha", sha))


def reply(item=V, unit="degF", more=False, ref=None, with_status_range=True):
    status = {"MoreDataAvailable": more, "MoreDataRef": ref}
    if with_status_range:
        status.update({"TimeFrom": T + timedelta(minutes=5), "TimeTo": T + timedelta(minutes=20)})
    return {"GetHistoryResponseStatus": status,
            "GetHistoryHistoryRecords": {"ValueItemId": item, "Unit": unit, "Type": "double", "List": {"HistoryRecord": [
                {"Value": "50", "State": 0, "TimeStamp": T}, {"Value": "52", "State": 0, "TimeStamp": T + timedelta(minutes=15)}]}}}


def run(tmp, response, **over):
    kw = dict(KW)
    kw.update(over)
    return pl.process_history(response, sm.load_mapping(mapping_file(tmp)), requested_id=kw.pop("requested_id", H),
                              binding=kw.pop("binding", None) or binding(tmp), requested_window=WINDOW, **kw)


# ------------------------------------------------------------------------------------------------ 1 valid recovered pair
def test_valid_pair_maps_the_actual_point_and_keeps_h_as_retrieval_evidence(tmp_path):
    res = run(tmp_path, reply())
    assert len(res.records) == 2 and res.batches
    meta = res.records[0]["source_metadata"]
    assert meta["point_id"] == V and meta["retrieval_history_item_id"] == H and meta["read_kind"] == "history"
    ev = res.evidence.to_mapping()
    sha = hashlib.sha256((tmp_path / "recovery.json").read_bytes()).hexdigest()
    assert meta["retrieval_binding_sha256"] == sha == ev["history_binding"]["recovery_sha256"]
    assert ev["history_binding"]["source_identity_basis"] == "operator_declared_unverified"
    assert "operator's own declaration" in ev["history_binding"]["note"]
    assert H not in json.dumps(ev) and V not in json.dumps(ev)                   # evidence never carries ids


# ------------------------------------------------------------------------------------------------ 2-6 mismatch / substitution
@pytest.mark.parametrize("item", [V2, H, "11/Synth/Plant/Asset1/Other", V + "x", V.lower().replace("synth", "SYNTH"), None])
def test_a_reply_that_does_not_name_exactly_v_is_refused(tmp_path, item):
    with pytest.raises(pl.PipelineError):
        run(tmp_path, reply(item=item))


def test_an_arbitrary_other_history_id_cannot_ride_on_a_valid_binding(tmp_path):
    with pytest.raises(pl.PipelineError):
        run(tmp_path, reply(), requested_id=H2)                                  # V2 is mapped, but the pair (H2, V) was never recovered


def test_the_binding_is_one_pair_only_so_another_mapped_point_is_never_substituted(tmp_path):
    with pytest.raises(pl.PipelineError):
        run(tmp_path, reply(item=V2, unit="W"))


def test_without_a_binding_a_history_id_request_is_still_refused(tmp_path):
    with pytest.raises(pl.PipelineError):
        pl.process_history(reply(), sm.load_mapping(mapping_file(tmp_path)), requested_id=H, **KW)


# ------------------------------------------------------------------------------------------------ 7-8 tampering and pin
@pytest.mark.parametrize("edit", [lambda d: d["history_items"][0].update(id=H2), lambda d: d["history_items"][0].update(value_item_id=V2),
                                  lambda d: d.update(extra=1), lambda d: d["counts"].update(note="x")])
def test_a_modified_recovery_file_is_refused_by_its_pinned_hash(tmp_path, edit):
    p, sha = write_recovery(tmp_path)
    doc = json.loads(p.read_text())
    edit(doc)
    p.write_text(json.dumps(doc))
    with pytest.raises(hr.RecoveryError, match="pinned SHA-256"):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)


def test_an_appended_byte_or_whitespace_change_is_refused(tmp_path):
    p, sha = write_recovery(tmp_path)
    p.write_bytes(p.read_bytes() + b"\n")
    with pytest.raises(hr.RecoveryError, match="pinned SHA-256"):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)


@pytest.mark.parametrize("sha", ["0" * 64, "", "abc", "A" * 64, None, "sha256:" + "0" * 64])
def test_a_wrong_or_malformed_pin_is_refused(tmp_path, sha):
    p, _ = write_recovery(tmp_path)
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)


# ------------------------------------------------------------------------------------------------ 9-11 origin and source
def test_recovery_origin_must_equal_the_declared_origin_both_ways(tmp_path):
    for file_origin, declared in ((LIVE, ORIGIN), (ORIGIN, LIVE)):
        p, sha = write_recovery(tmp_path, recovery_doc(origin=file_origin), name=f"r_{file_origin}.json")
        with pytest.raises(hr.RecoveryError, match="lab and live never cross"):
            hr.load_binding(p, origin=declared, source_code=SOURCE, expected_sha256=sha)


def test_binding_origin_or_source_must_equal_the_declared_run_and_the_mapping(tmp_path):
    good = binding(tmp_path)
    with pytest.raises(pl.PipelineError):
        run(tmp_path, reply(), binding=hr.HistoryBinding(H, V, LIVE, SOURCE, good.recovery_sha256))           # binding says live, run says lab
    with pytest.raises(pl.PipelineError):
        run(tmp_path, reply(), binding=hr.HistoryBinding(H, V, ORIGIN, "OTHER-SOURCE", good.recovery_sha256))  # binding declared another source
    with pytest.raises(sm.MappingError):
        run(tmp_path, reply(), origin=LIVE, binding=hr.HistoryBinding(H, V, LIVE, SOURCE, good.recovery_sha256))   # mapping is lab: gate applies
    with pytest.raises(sm.MappingError):
        run(tmp_path, reply(), source_code="OTHER-SOURCE", binding=hr.HistoryBinding(H, V, ORIGIN, "OTHER-SOURCE", good.recovery_sha256))


# ------------------------------------------------------------------------------------------------ 12-14 missing / invalid evidence
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_missing_symlinked_oversized_or_unreadable_recovery_files_are_refused(tmp_path):
    _, sha = write_recovery(tmp_path)
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(tmp_path / "absent.json", origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "recovery.json")
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(link, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (64 * 1024 + 1))
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(big, origin=ORIGIN, source_code=SOURCE, expected_sha256=hashlib.sha256(big.read_bytes()).hexdigest())
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(tmp_path, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)       # a directory


@pytest.mark.parametrize("raw", [b"not json", b"[]", json.dumps({"format": "other/1"}).encode(),
                                 json.dumps({**recovery_doc(), "format": "ebo-ews-history-item-recovery/2"}).encode()])
def test_an_invalid_or_wrong_format_recovery_file_is_refused(tmp_path, raw):
    p = tmp_path / "r.json"
    p.write_bytes(raw)
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize("doc", [recovery_doc(counts={"outcome": "request_timeout"}), recovery_doc(counts={}), recovery_doc(history_items=[]),
                                 recovery_doc(history_items=recovery_doc()["history_items"] * 2), recovery_doc(history_items=["x"])])
def test_a_failed_empty_or_ambiguous_recovery_is_refused(tmp_path, doc):
    p, sha = write_recovery(tmp_path, doc)
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)


@pytest.mark.parametrize("h,v", [("01/Synth/x", V), (H, "01/Synth/x"), ("11/Synth/x", V), (H, "03/Synth/x"), ("", V), (H, ""),
                                 (H, None), (None, V), (" " + H, V), (H, V + " "), (H + "\n", V), (H, V + "\x00")])
def test_ids_outside_the_03_and_11_families_or_not_exact_are_refused(tmp_path, h, v):
    p, sha = write_recovery(tmp_path, recovery_doc(h=h, v=v))
    with pytest.raises(hr.RecoveryError):
        hr.load_binding(p, origin=ORIGIN, source_code=SOURCE, expected_sha256=sha)


# ------------------------------------------------------------------------------------------------ 15 probe request side (runner)
def probe_file(tmp: Path, request_ids, response=None, origin=ORIGIN, **row) -> Path:
    body = {"request_ordinal": 1, "operation": "GetHistory", "attempt": 1, "outcome": "ok", "request_ids": request_ids,
            "window_start": WINDOW[0].isoformat(), "window_end": WINDOW[1].isoformat(),
            "raw_response": json.loads(json.dumps(response if response is not None else reply(), default=lambda m: m.isoformat()))}
    body.update(row)
    p = tmp / "probe.json"
    p.write_text(json.dumps({"format": "ebo-ews-ops-probe-results/1", "evidence_origin": origin, "results": [body]}))
    return p


def process(tmp, probe, recovery=None, requested=None, **kw):
    rec, sha = (recovery or write_recovery(tmp))
    return rn.process_file("GetHistory", probe, mapping_file(tmp), origin=ORIGIN, source_code=SOURCE, retrieved_at=RETRIEVED,
                           requested_ids=requested or [H], history_recovery=rec, recovery_sha256=kw.pop("sha", sha), sent_at=RETRIEVED, **kw)


def test_runner_valid_pair_end_to_end_records_both_windows_and_the_pin(tmp_path, monkeypatch):
    monkeypatch.setattr(ops_probe, "LOCAL_OUT", tmp_path / "local_out")
    (tmp_path / "local_out").mkdir()
    report = process(tmp_path, probe_file(tmp_path, [H]))
    rn.write_outputs(report, tmp_path / "local_out" / "run1")
    ev = json.loads((tmp_path / "local_out" / "run1" / "evidence.json").read_text())["evidence"]
    assert ev["window"]["start"].startswith("2026-12-05T10:30") and ev["response_range"]["start"] == "2026-12-05T11:05:00Z"
    run_doc = json.loads((tmp_path / "local_out" / "run1" / "run.json").read_text())
    assert run_doc["input_sha256"]["history_recovery"] == report.recovery_sha256 and report.result.records


@pytest.mark.parametrize("ids", [[H2], [V], [H, H2], [], None])
def test_a_probe_not_requested_for_exactly_h_is_refused(tmp_path, ids):
    with pytest.raises(rn.RunnerError):
        process(tmp_path, probe_file(tmp_path, ids))


def test_requested_id_flag_must_equal_h_and_a_bare_response_cannot_prove_the_request(tmp_path):
    with pytest.raises(rn.RunnerError):
        process(tmp_path, probe_file(tmp_path, [H]), requested=[H2])
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps(json.loads(probe_file(tmp_path, [H]).read_text())["results"][0]["raw_response"]))
    with pytest.raises(rn.RunnerError, match="ops-probe result file"):
        process(tmp_path, bare)


def test_runner_refuses_probe_origin_wrong_pin_and_half_flags(tmp_path):
    with pytest.raises(rn.RunnerError, match="lab and live never cross"):
        process(tmp_path, probe_file(tmp_path, [H], origin=LIVE))
    with pytest.raises(rn.RunnerError):
        process(tmp_path, probe_file(tmp_path, [H]), sha="0" * 64)
    with pytest.raises(rn.RunnerError):
        rn.process_file("GetHistory", probe_file(tmp_path, [H]), mapping_file(tmp_path), origin=ORIGIN, source_code=SOURCE,
                        retrieved_at=RETRIEVED, requested_ids=[H], history_recovery=tmp_path / "recovery.json")
    with pytest.raises(rn.RunnerError):
        rn.process_file("GetValues", probe_file(tmp_path, [H]), mapping_file(tmp_path), origin=ORIGIN, source_code=SOURCE,
                        retrieved_at=RETRIEVED, history_recovery=tmp_path / "recovery.json", recovery_sha256="0" * 64)


# ------------------------------------------------------------------------------------------------ 16-19 pagination and windows
def test_more_data_false_with_a_reference_is_a_contradiction_not_completeness(tmp_path):
    ev = run(tmp_path, reply(more=False, ref="ref-1")).evidence.to_mapping()
    assert ev["all_pages_retrieved"] is False and ev["pagination_contradiction"] is True and ev["more_data_reference_left"] is True
    assert ev["pages_retrieved"] == 1                                              # the reference is recorded, never followed


def test_more_data_false_without_a_reference_is_all_pages(tmp_path):
    ev = run(tmp_path, reply(more=False)).evidence.to_mapping()
    assert ev["all_pages_retrieved"] is True and ev["pagination_contradiction"] is False


def test_unknown_more_data_is_not_all_pages_and_not_a_contradiction(tmp_path):
    r = reply()
    r["GetHistoryResponseStatus"].pop("MoreDataAvailable")
    ev = run(tmp_path, r).evidence.to_mapping()
    assert ev["all_pages_retrieved"] is False and ev["pagination_contradiction"] is False
    r["GetHistoryResponseStatus"].update(MoreDataAvailable=True, MoreDataRef="x")
    ev = run(tmp_path, r).evidence.to_mapping()
    assert ev["all_pages_retrieved"] is False and ev["pagination_contradiction"] is False


def test_requested_window_and_response_range_are_recorded_separately(tmp_path):
    ev = run(tmp_path, reply()).evidence.to_mapping()
    assert ev["window"] == {"start": "2026-12-05T10:30:00Z", "end": "2026-12-05T11:30:00Z"}
    assert ev["response_range"] == {"start": "2026-12-05T11:05:00Z", "end": "2026-12-05T11:20:00Z"}
    none = run(tmp_path, reply(with_status_range=False)).evidence.to_mapping()
    assert none["response_range"] == {"start": None, "end": None} and none["window"] == ev["window"]


def test_without_a_supplied_request_window_none_is_invented(tmp_path):
    m = sm.load_mapping(mapping_file(tmp_path))
    ev = pl.process_history(reply(item=V), m, requested_id=V, **KW).evidence.to_mapping()
    assert ev["window"] == {"start": None, "end": None} and ev["response_range"]["start"] == "2026-12-05T11:05:00Z"


def test_the_unit_is_checked_against_v_not_h_and_none_is_never_turned_into_a_unit(tmp_path):
    res = run(tmp_path, reply(unit="degC"))                                         # mapping point V declares degF
    assert res.records == [] and res.dropped == {"source_unit_mismatch": 2}
    for unit in ("none", "None", None):
        res = run(tmp_path, reply(unit=unit))
        assert res.records and res.evidence.to_mapping()["reply_unit_reported"] is False      # not reported: not compared, not inferred
    assert run(tmp_path, reply(unit="degF")).evidence.to_mapping()["reply_unit_reported"] is True


def test_nothing_is_defaulted_state_rules_and_timestamps_still_drop_rows(tmp_path):
    r = reply()
    rows = r["GetHistoryHistoryRecords"]["List"]["HistoryRecord"]
    rows[0]["State"], rows[1]["TimeStamp"] = 7, None
    res = run(tmp_path, r)
    assert res.records == [] and res.dropped == {"quality_unmapped": 1, "timestamp_unavailable": 1}
