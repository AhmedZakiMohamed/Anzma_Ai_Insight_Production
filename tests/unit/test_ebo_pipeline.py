"""Offline pipeline: SOAP-shaped (synthetic) responses -> wire -> readings -> normalize -> approved mapping -> Core batches + evidence.

All responses are SYNTHETIC dicts following the verified WSDL element names; they are not recordings of EBO output. The State
tokens ("0", "1", ...) and the mapping rules that use them are arbitrary test data: they say nothing about EBO's real vocabulary.
No network, no Core."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from connectors.ebo_ews import mapping as sm
from connectors.ebo_ews import pipeline as pl
from connectors.ebo_ews.mapping import MappingError, MappingNotApproved
from tests.fixtures.ebo_ews.synthetic import SOURCE, approve, mapping_doc

T = datetime(2026, 12, 5, 11, 0, 0, tzinfo=timezone.utc)
RETRIEVED = datetime(2026, 12, 5, 11, 5, 0, tzinfo=timezone.utc)
TEMP, POWER, ALARM_SRC = "01/Synth/Plant/Asset1/Temp", "01/Synth/Plant/Asset4/Power", "05/Synth/Plant/Asset1/Alarm"
ORIGIN = "lab_restored_backup"
POLICY = pl.AlarmTimePolicy("occurrence", sm.APPROVER)
IDS = iter(f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 1000))
KW = dict(origin=ORIGIN, source_code=SOURCE, retrieved_at=RETRIEVED, sent_at=RETRIEVED, new_id=lambda: next(IDS))


def doc():
    d = mapping_doc()
    d["points"][0]["quality_rules"] = {"0": "GOOD", "1": "UNCERTAIN", "2": "BAD"}
    d["points"][1]["quality_rules"] = {"0": "GOOD"}
    d["alarm_sources"][0]["transition_map"] = {"1": "hvac_fault", "2": "hvac_recovered"}
    d["alarm_sources"][0]["severity_map"] = {"2": "CRITICAL", "1": "WARNING"}
    return d


def approved():
    return sm.parse_mapping(approve(doc()))


def vitem(i, v, state=0, ts=T):
    return {"Id": i, "State": state, "Value": v, "TimeStamp": ts}


VALUES = {"GetValuesItems": {"ValueItem": [
    vitem(TEMP, "68.0"),                             # mapped: 68 degF -> 20 C, GOOD
    vitem(POWER, "1500", state=0),                   # mapped: 1500 W -> 1.5 kW
    vitem("01/Synth/Plant/Asset9/Other", "5"),       # not in the mapping
    vitem(TEMP, "70", ts=None),                      # no sample time
    vitem(TEMP, "71", state=9),                      # State not in the quality rules (unknown stays unknown)
    vitem(POWER, "On"),                              # unsupported value text
    vitem(POWER, "9", ts=datetime(2026, 12, 5, 11, 0, 0))]},   # naive timestamp: zone unknown
    "GetValuesErrorResults": {"ErrorResult": [{"Id": "01/Synth/Plant/Asset5/Bad", "Message": "TIMEOUT"}]}}


# ----------------------------------------------------------------------------- gates
def test_an_unapproved_or_changed_mapping_and_a_wrong_origin_are_refused():
    draft = sm.parse_mapping(doc())
    with pytest.raises(MappingNotApproved):
        pl.process_values(VALUES, draft, **KW)
    changed = approve(doc())
    changed["points"][0]["quality_rules"]["0"] = "BAD"                     # content changed after approval
    with pytest.raises(MappingNotApproved):
        pl.process_values(VALUES, sm.parse_mapping(changed), **KW)
    with pytest.raises(MappingError):
        pl.process_values(VALUES, approved(), **{**KW, "origin": "live_customer_site"})      # lab mapping, live run
    with pytest.raises(MappingError):
        pl.process_values(VALUES, approved(), **{**KW, "source_code": "EBO-OTHER"})
    live = approve({**doc(), "origin": "live_customer_site"})
    with pytest.raises(MappingError):
        pl.process_values(VALUES, sm.parse_mapping(live), **KW)                              # live mapping, lab run


def test_the_policy_is_explicit_and_belongs_to_ahmed_zaki_alone():
    with pytest.raises(TypeError):
        pl.AlarmTimePolicy()                                                                 # no default
    for bad in (("occurrence", "Someone Else"), ("both", sm.APPROVER), ("", sm.APPROVER)):
        with pytest.raises(pl.PipelineError):
            pl.AlarmTimePolicy(*bad)


# ----------------------------------------------------------------------------- GetValues
def test_values_end_to_end_with_partial_failures():
    ids = [TEMP, POWER, "01/Synth/Plant/Asset9/Other", "01/Synth/Plant/Asset5/Bad", "01/Synth/Plant/Asset5/Missing"]
    res = pl.process_values(VALUES, approved(), requested_ids=ids, **KW)
    assert [(r["metric_code"], r["value"], r["unit"], r["quality"]) for r in res.records] == [
        ("temperature", pytest.approx(20.0), "C", "GOOD"), ("power_kw", pytest.approx(1.5), "kW", "GOOD")]
    assert all(r["observed_at"] == "2026-12-05T11:00:00Z" for r in res.records)
    assert all(r["source_metadata"]["retrieved_at"] == "2026-12-05T11:05:00Z" for r in res.records)   # retrieval time is NOT the sample time
    assert res.dropped == {"unmapped": 1, "timestamp_unavailable": 1, "quality_unmapped": 1, "value_not_numeric": 1,
                           "timestamp_zone_unknown": 1, "not_returned": 1}
    (batch,) = res.batches
    assert batch["contract_version"] == "1.0" and batch["source"]["source_code"] == SOURCE and len(batch["records"]) == 2
    ev = res.evidence.to_mapping()
    assert ev["evidence_origin"] == ORIGIN and ev["id_errors_by_code"] == {"TIMEOUT": 1} and ev["records_read"] == 8
    assert ev["records_mapped"] == 2 and ev["batches_sent"] == 0 and ev["all_pages_retrieved"] is True


def test_nothing_mappable_produces_no_batch_and_the_evidence_still_counts():
    res = pl.process_values({"GetValuesItems": {"ValueItem": [vitem("01/x", "1")]}}, approved(), **KW)
    assert res.batches == [] and res.records == [] and res.dropped == {"unmapped": 1}


def test_a_malformed_response_produces_nothing():
    with pytest.raises(pl.PipelineError) as info:
        pl.process_values({"GetValuesItems": {"ValueItem": [{"State": 0}]}}, approved(), **KW)
    assert "verified shape" in str(info.value)
    with pytest.raises(pl.PipelineError):
        pl.process_values([], approved(), **KW)


def test_rerunning_the_same_response_gives_identical_records():
    a = pl.process_values(VALUES, approved(), **KW)
    b = pl.process_values(VALUES, approved(), **KW)
    assert a.records == b.records and a.batches[0]["batch_id"] != b.batches[0]["batch_id"]


# ----------------------------------------------------------------------------- GetHistory
HIST = "03/Synth/Plant/Asset1/Trend"


def history(unit="degF", item=TEMP, more=False, ref=None):
    return {"GetHistoryResponseStatus": {"MoreDataAvailable": more, "MoreDataRef": ref, "TimeFrom": T, "TimeTo": T + timedelta(hours=1)},
            "GetHistoryHistoryRecords": {"ValueItemId": item, "Unit": unit, "Type": "Float", "List": {"HistoryRecord": [
                {"Value": "50", "State": 0, "TimeStamp": T}, {"Value": "52", "State": 0, "TimeStamp": None},
                {"Value": "x", "State": 0, "TimeStamp": T + timedelta(minutes=1)}]}}}


def test_history_rows_normalise_and_paging_facts_are_recorded_not_followed():
    res = pl.process_history(history(more=True, ref="r"), approved(), requested_id=TEMP, requested_window=(T - timedelta(minutes=5), T + timedelta(hours=1, minutes=5)), **KW)
    assert [r["value"] for r in res.records] == [pytest.approx(10.0)]                       # 50 degF -> 10 C
    assert res.dropped == {"timestamp_unavailable": 1, "value_not_numeric": 1}
    ev = res.evidence.to_mapping()
    assert ev["more_data_reference_left"] is True and ev["all_pages_retrieved"] is False
    assert ev["window"] == {"start": "2026-12-05T10:55:00Z", "end": "2026-12-05T12:05:00Z"}                # the REQUEST
    assert ev["response_range"] == {"start": "2026-12-05T11:00:00Z", "end": "2026-12-05T12:00:00Z"}      # the reply's own range
    assert pl.process_history(history(), approved(), requested_id=TEMP, **KW).evidence.all_pages_retrieved is True
    unknown = history()
    unknown["GetHistoryResponseStatus"].pop("MoreDataAvailable")
    assert pl.process_history(unknown, approved(), requested_id=TEMP, **KW).evidence.all_pages_retrieved is False   # unknown is not 'all'


def test_history_for_another_item_or_with_a_different_unit_is_not_ingested():
    with pytest.raises(pl.PipelineError):
        pl.process_history(history(item="01/Synth/Plant/Asset4/Power"), approved(), requested_id=TEMP, **KW)
    res = pl.process_history(history(unit="degC"), approved(), requested_id=TEMP, **KW)
    assert res.records == [] and res.batches == [] and res.dropped == {"source_unit_mismatch": 3}
    assert pl.process_history(history(unit=None), approved(), requested_id=TEMP, **KW).records       # unit not reported: cannot be compared


# ----------------------------------------------------------------------------- GetAlarmEvents
def alarm(i, src=ALARM_SRC, state=1, prio=2, occ=T, tra=None):
    return {"ID": i, "SourceID": src, "Acknowledgeable": 1, "TimeStampOccurrence": occ, "TimeStampTransition": tra or occ,
            "Priority": prio, "State": state, "Type": "t", "Message": "m"}


ALARMS = {"GetAlarmEventsResponseStatus": {"MoreDataAvailable": False}, "GetAlarmEventsAlarmEvents": {"AlarmEvent": [
    alarm("e1"),                                                         # mapped
    alarm("e2", src="05/Synth/other"),                                   # unmapped source
    alarm("e3", state=7),                                                # transition token not in the map
    alarm("e4", prio=7),                                                 # priority token not in the map
    alarm("e5", occ=T - timedelta(days=2)),                              # outside the window
    alarm("e6", occ=None, tra=None),                                     # no timestamp
    alarm("e7", state=2, occ=T + timedelta(minutes=1))]}}                # mapped (recovery)
WINDOW = dict(window_start=T - timedelta(hours=1), window_end=T + timedelta(hours=1))


def test_alarms_end_to_end_with_the_window_applied_client_side():
    res = pl.process_alarms(ALARMS, approved(), policy=POLICY, **WINDOW, **KW)
    assert [(r["source_event_id"], r["event_type"], r["severity"]) for r in res.records] == [
        ("e1", "hvac_fault", "CRITICAL"), ("e7", "hvac_recovered", "CRITICAL")]
    assert res.dropped == {"unmapped": 1, "transition_unmapped": 1, "severity_unmapped": 1, "outside_window": 1, "timestamp_unavailable": 1}
    assert res.evidence.to_mapping()["window"]["start"] == "2026-12-05T10:00:00Z"
    again = pl.process_alarms(ALARMS, approved(), policy=POLICY, **WINDOW, **KW)
    assert again.records == res.records                                  # deterministic ids: a resend is idempotent


def test_the_chosen_alarm_timestamp_decides_observed_at_and_is_never_picked_automatically():
    both = {"GetAlarmEventsAlarmEvents": {"AlarmEvent": [alarm("e1", occ=T, tra=T + timedelta(seconds=30))]}}
    occ = pl.process_alarms(both, approved(), policy=pl.AlarmTimePolicy("occurrence", sm.APPROVER), **WINDOW, **KW)
    tra = pl.process_alarms(both, approved(), policy=pl.AlarmTimePolicy("transition", sm.APPROVER), **WINDOW, **KW)
    assert occ.records[0]["observed_at"] == "2026-12-05T11:00:00Z" and tra.records[0]["observed_at"] == "2026-12-05T11:00:30Z"
    with pytest.raises(TypeError):
        pl.process_alarms(both, approved(), **WINDOW, **KW)                                  # no policy: refused


def test_the_alarm_window_must_be_utc_and_ordered():
    for w in ({"window_start": T.replace(tzinfo=None), "window_end": T + timedelta(hours=1)},
              {"window_start": T, "window_end": T - timedelta(hours=1)}):
        with pytest.raises(pl.PipelineError):
            pl.process_alarms(ALARMS, approved(), policy=POLICY, **w, **KW)


# ----------------------------------------------------------------------------- evidence stays technical
def test_evidence_carries_no_attestation_or_coverage_claim():
    ev = pl.process_values(VALUES, approved(), **KW).evidence.to_mapping()
    assert "not an attestation" in ev["note"]
    assert not any(k for k in ev if "attest" in k or "coverage" in k or "complete" in k)
