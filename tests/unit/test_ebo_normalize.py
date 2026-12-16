"""Normalisation, batch building and retrieval evidence. Synthetic readings in the connector's own model; no EBO contact."""
from __future__ import annotations

import os
import json
import math
import re
import stat
from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import batch as bt
from connectors.ebo_ews import mapping as m
from connectors.ebo_ews import normalize as nz
from connectors.ebo_ews.evidence import RetrievalEvidence
from connectors.ebo_ews.readings import EwsAlarm, EwsHistoryRow, EwsReading
from tests.fixtures.ebo_ews.synthetic import T0, approved_mapping

TEMP, POWER, ALARM = "01/Synth/Plant/Asset1/Temp", "01/Synth/Plant/Asset4/Power", "05/Synth/Plant/Asset1/Alarm"
RETRIEVED = T0 + timedelta(minutes=3)
Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z")


def vals(*readings):
    return nz.normalize_values(readings, approved_mapping(), retrieved_at=RETRIEVED)


def test_mapped_value_becomes_a_core_telemetry_record():
    res = vals(EwsReading(TEMP, 212.0, "ok", T0), EwsReading(POWER, 1500, "ok", T0))
    temp, power = res.records
    assert temp["record_type"] == "telemetry" and temp["asset"] == {"external_id": "00/Synth/Plant/Asset1"}
    assert temp["metric_code"] == "temperature" and temp["unit"] == "C" and temp["value"] == pytest.approx(100.0)
    assert temp["observed_at"] == "2026-12-05T10:00:00Z" and temp["quality"] == "GOOD"
    assert power["unit"] == "kW" and power["value"] == 1.5
    meta = temp["source_metadata"]
    assert meta["point_id"] == TEMP and meta["source_unit"] == "degF" and meta["evidence_origin"] == "lab_restored_backup"
    assert meta["mapping_digest"].startswith("sha256:") and res.read == 2 and not res.dropped


def test_unmapped_and_name_similar_ids_never_pass():
    res = vals(EwsReading("01/Synth/Plant/Asset1/Temp2", 1.0, "ok", T0), EwsReading("01/Synth/Plant/Asset1/temp", 1.0, "ok", T0),
               EwsReading("01/Synth/Plant/Asset5/Level", 1.0, "ok", T0))
    assert res.records == [] and res.dropped == {"unmapped": 3}


def test_missing_sample_time_is_never_replaced_by_retrieval_time():
    res = vals(EwsReading(TEMP, 20.0, "ok", None))
    assert res.records == [] and res.dropped == {"timestamp_unavailable": 1}   # nothing for Core: the semantics are unverified
    # even a sent record keeps EBO's time as observed_at and the retrieval time apart
    sent = vals(EwsReading(TEMP, 20.0, "ok", T0)).records[0]
    assert sent["observed_at"] != sent["source_metadata"]["retrieved_at"] == "2026-12-05T10:03:00Z"


def test_naive_time_has_no_known_zone_and_is_dropped():
    res = vals(EwsReading(TEMP, 20.0, "ok", datetime(2026, 12, 5, 10, 0, 0)))
    assert res.records == [] and res.dropped == {"timestamp_zone_unknown": 1}


def test_offset_times_are_converted_to_utc_z_with_fraction_kept():
    cairo = timezone(timedelta(hours=2))
    rec = vals(EwsReading(TEMP, 20.0, "ok", datetime(2026, 12, 5, 12, 0, 0, 250000, tzinfo=cairo))).records[0]
    assert rec["observed_at"] == "2026-12-05T10:00:00.250000Z" and Z.fullmatch(rec["observed_at"])


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, "21.5", None, [1]])
def test_non_numeric_values_are_dropped_not_coerced(value):
    res = vals(EwsReading(TEMP, value, "ok", T0))
    assert res.records == [] and res.dropped == {"value_not_numeric": 1}


def test_quality_comes_only_from_explicit_rules_never_a_default():
    res = vals(EwsReading(TEMP, 20.0, "stale", T0), EwsReading(TEMP, 20.0, "fault", T0),
               EwsReading(TEMP, 20.0, "mystery", T0), EwsReading(TEMP, 20.0, None, T0), EwsReading(TEMP, 20.0, "OK", T0))
    assert [r["quality"] for r in res.records] == ["UNCERTAIN", "BAD"]
    assert res.dropped == {"quality_unmapped": 3}      # unlisted, missing, and a different case: never GOOD, never UNKNOWN


def test_history_rows_normalise_the_same_way_with_their_own_read_kind():
    res = nz.normalize_history([EwsHistoryRow(TEMP, T0, 32.0, "ok"), EwsHistoryRow(TEMP, None, 32.0, "ok")], approved_mapping(), retrieved_at=RETRIEVED)
    assert len(res.records) == 1 and res.records[0]["source_metadata"]["read_kind"] == "history" and res.dropped == {"timestamp_unavailable": 1}


def alarms(*items):
    return nz.normalize_alarms(items, approved_mapping(), retrieved_at=RETRIEVED)


def test_alarm_becomes_a_core_event_only_through_explicit_maps():
    res = alarms(EwsAlarm(ALARM, "raised", T0, alarm_id="occ-1", priority="high", text="x" * 600))
    ev = res.records[0]
    assert ev["record_type"] == "event" and ev["source_event_id"] == "occ-1" and ev["event_type"] == "hvac_fault"
    assert ev["severity"] == "CRITICAL" and ev["asset"] == {"external_id": "00/Synth/Plant/Asset1"} and ev["observed_at"] == "2026-12-05T10:00:00Z"
    assert len(ev["details"]["message"]) == 500 and ev["source_metadata"]["message_truncated"] is True


def test_alarm_drops_are_counted_by_reason():
    res = alarms(EwsAlarm("05/other", "raised", T0, priority="high"), EwsAlarm(ALARM, "acknowledged", T0, priority="high"),
                 EwsAlarm(ALARM, "raised", T0, priority="urgent"), EwsAlarm(ALARM, "raised", None, priority="high"),
                 EwsAlarm(ALARM, "raised", datetime(2026, 12, 5), priority="high"), EwsAlarm(ALARM, None, T0, priority="high"))
    assert res.records == [] and res.dropped == {"unmapped": 1, "transition_unmapped": 2, "severity_unmapped": 1,
                                                 "timestamp_unavailable": 1, "timestamp_zone_unknown": 1}


def test_alarm_event_id_is_deterministic_across_retries_and_bounded():
    a = EwsAlarm(ALARM, "raised", T0, priority="high")
    first, second = alarms(a).records[0]["source_event_id"], alarms(a).records[0]["source_event_id"]
    assert first == second and first.startswith("ebo-") and len(first) <= 128
    assert alarms(EwsAlarm(ALARM, "cleared", T0, priority="low")).records[0]["source_event_id"] != first
    assert alarms(EwsAlarm(ALARM, "raised", T0, alarm_id="x" * 200, priority="high")).records[0]["source_event_id"].startswith("ebo-")


def test_offline_semantics_are_not_produced():
    types = {r["event_type"] for r in alarms(EwsAlarm(ALARM, "raised", T0, priority="high"), EwsAlarm(ALARM, "cleared", T0, priority="low")).records}
    assert types == {"hvac_fault", "hvac_recovered"} and not types & m.DENIED_EVENT_TYPES


# ----------------------------------------------------------------------------- batches
def test_batches_are_valid_ingest_1_0_envelopes_and_chunked():
    mp = approved_mapping()
    recs = vals(EwsReading(TEMP, 20.0, "ok", T0)).records * 2500
    ids = iter(f"00000000-0000-4000-8000-{n:012d}" for n in range(10))
    out = bt.build_batches(recs, mp, delivery_mode="LIVE", sent_at=RETRIEVED, new_id=lambda: next(ids))
    assert [len(b["records"]) for b in out] == [1000, 1000, 500]
    first = out[0]
    assert first["contract_version"] == "1.0" and first["delivery_mode"] == "LIVE" and first["sent_at"] == "2026-12-05T10:03:00Z"
    assert first["source"] == {"source_code": "EBO-SYNTH-LAB", "connector": {"name": "anzma.ebo-ews", "version": "0.1.0"}}
    assert first["building_code"] == "MAIN-TOWER" and len({b["batch_id"] for b in out}) == 3
    assert json.dumps(first)  # serialisable, finite numbers only


def test_batches_refuse_unapproved_mapping_and_bad_mode():
    draft = m.parse_mapping(__import__("tests.fixtures.ebo_ews.synthetic", fromlist=["x"]).mapping_doc())
    with pytest.raises(m.MappingNotApproved):
        bt.build_batches([], draft, delivery_mode="LIVE", sent_at=RETRIEVED)
    with pytest.raises(ValueError):
        bt.build_batches([], approved_mapping(), delivery_mode="REPLAY", sent_at=RETRIEVED)
    with pytest.raises(ValueError):
        bt.build_batches([], approved_mapping(), delivery_mode="LIVE", sent_at=datetime(2026, 12, 5))   # naive clock refused


def test_no_inventory_fields_leak_as_facts():
    rec = vals(EwsReading(TEMP, 20.0, "ok", T0)).records[0]
    assert set(rec) == {"record_type", "asset", "metric_code", "value", "unit", "observed_at", "quality", "source_metadata"}


# ----------------------------------------------------------------------------- evidence vs attestation
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_clean_complete_retrieval_yields_evidence_but_no_attestation(tmp_path):
    ev = RetrievalEvidence("GetValues", "lab_restored_backup", "EBO-SYNTH-LAB", "2026-12-05T10:03:00Z", pages_retrieved=3,
                           all_pages_retrieved=True, records_read=10, records_mapped=10)
    doc = ev.to_mapping()
    assert doc["all_pages_retrieved"] is True and doc["id_errors_by_code"] == {} and doc["dropped_by_reason"] == {}
    keys = " ".join(doc).lower()
    assert not any(word in keys for word in ("attest", "coverage", "complete"))      # paging fact only; no coverage claim
    assert "not an attestation" in doc["note"]
    out = tmp_path / "evidence.json"
    ev.write(out)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600 and json.loads(out.read_text())["format"] == "ebo-ews-retrieval-evidence/1"
    assert [p.name for p in tmp_path.iterdir()] == ["evidence.json"]                  # no attestation artifact next to it
