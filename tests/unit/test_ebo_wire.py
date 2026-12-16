"""Request builders and response parsers for GetValues / GetHistory / GetAlarmEvents.

The names come from the saved lab WSDL (``wsdl-shape``). The responses below are SYNTHETIC dicts that follow those names:
they are not recordings of EBO output, so they prove the parser's handling of the declared shape, not EBO's behaviour.
Nothing here contacts EBO. The WSDL file itself is never committed; the serialisation check below runs only when a local
copy exists and is fully offline."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from connectors.ebo_ews import ops_request as rq
from connectors.ebo_ews import wire
from connectors.ebo_ews.client import EwsSchemaMismatch, ZeepEwsClient
from connectors.ebo_ews.config import EboConfig
from tests.fixtures.ebo_ews.synthetic import approved_mapping

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
VALUES = tuple(f"01/Synth/Plant/Asset{n}/P" for n in range(1, 6))
AF = rq.AlarmFilter(priority_from=1, priority_to=3, types=("synthetic-type",))     # synthetic values
REQS = rq.build_requests(VALUES, "03/Synth/Plant/Asset7/Trend", NOW, AF)
LOCAL_WSDL = Path(__file__).resolve().parents[2] / "local_out" / "ebo_p5000.wsdl"


# ----------------------------------------------------------------------------- requests
def test_get_values_kwargs():
    assert wire.request_kwargs(REQS[0]) == {"version": "1.2", "GetValuesIds": {"Id": list(VALUES)}}


def test_get_history_kwargs_carry_one_id_and_the_utc_window_but_no_row_limit():
    kw = wire.request_kwargs(REQS[1])
    assert kw == {"version": "1.2", "GetHistoryParameter": {"Id": "03/Synth/Plant/Asset7/Trend"},
                  "GetHistoryFilter": {"TimeFrom": NOW - timedelta(minutes=65), "TimeTo": NOW - timedelta(minutes=5)}}
    assert "max_rows" not in str(kw) and "MoreDataRef" not in str(kw)          # nothing to page or cap in the WSDL


def test_get_alarm_events_sends_only_the_filter_fields_that_were_set_and_never_an_empty_filter():
    kw = wire.request_kwargs(REQS[2])
    assert kw == {"version": "1.2", "GetAlarmEventsParameter": {},
                  "GetAlarmEventsFilter": {"PriorityFrom": 1, "PriorityTo": 3, "Types": {"Type": ["synthetic-type"]}}}
    only_types = rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=1), window_end=NOW, alarm_filter=rq.AlarmFilter(types=("t",)))
    assert wire.request_kwargs(only_types)["GetAlarmEventsFilter"] == {"Types": {"Type": ["t"]}}
    for empty in (None, rq.AlarmFilter()):
        with pytest.raises(rq.RequestInvalid):
            wire.request_kwargs(rq.OpsRequest("GetAlarmEvents", window_start=NOW - timedelta(hours=1), window_end=NOW, alarm_filter=empty))


def test_no_write_or_metadata_flag_is_ever_sent():
    for r in REQS:
        assert "metadata" not in wire.request_kwargs(r)


def test_invalid_requests_are_refused_before_building():
    with pytest.raises(rq.RequestInvalid):
        wire.request_kwargs(rq.OpsRequest("GetValues", ids=VALUES[:2]))
    with pytest.raises(rq.RequestInvalid):
        wire.request_kwargs(rq.OpsRequest("SetValues", ids=VALUES))


def test_the_client_uses_the_wire_builder_and_maps_a_bad_request_to_schema_mismatch(monkeypatch):
    pytest.importorskip("requests")   # the real transport is imported before the gate is reached
    seen = {}

    class Svc:
        def GetValues(self, **kw):
            seen.update(kw)
            return {"GetValuesItems": {"ValueItem": []}}

    c = ZeepEwsClient(EboConfig(base_url="https://ebo.example.test", user="u", password="p"), extra_operations=rq.PHASE2_READ_OPERATIONS)
    monkeypatch.setattr(ZeepEwsClient, "_zeep_service", lambda self: (None, Svc()))
    c._invoke_zeep("GetValues", {"ops_request": REQS[0]})
    assert seen == wire.request_kwargs(REQS[0])
    with pytest.raises(EwsSchemaMismatch):
        c._invoke_zeep("GetValues", {"ops_request": rq.OpsRequest("GetValues", ids=VALUES[:1])})
    with pytest.raises(EwsSchemaMismatch):
        c._invoke_zeep("GetValues", {})


@pytest.mark.skipif(not LOCAL_WSDL.exists(), reason="local lab WSDL not present")
def test_every_request_serialises_against_the_saved_wsdl_offline():
    pytest.importorskip("zeep")
    from zeep import Client, Settings
    from zeep.exceptions import TransportError
    from zeep.transports import Transport

    class Offline(Transport):
        def load(self, url):
            if str(url).lower().startswith(("http://", "https://")):
                raise TransportError("offline")
            return super().load(url)

        def get(self, *a, **k):
            raise TransportError("offline")

        post = post_xml = get

    client = Client(str(LOCAL_WSDL), transport=Offline(), settings=Settings(strict=False))
    binding = next(iter(client.wsdl.bindings.values()))
    for r in REQS:
        assert binding._operations[r.operation].create(**wire.request_kwargs(r)).content is not None


# ----------------------------------------------------------------------------- responses
T = datetime(2026, 12, 5, 11, 59, 30, tzinfo=timezone.utc)


def test_parse_values_keeps_timestamp_state_and_numeric_text():
    res = wire.parse_values({"GetValuesItems": {"ValueItem": [
        {"Id": "01/a", "State": 0, "Value": "21.5", "TimeStamp": T},
        {"Id": "01/b", "State": 7, "Value": "On", "TimeStamp": None},
        {"Id": "01/c", "State": None, "Value": "1e3", "TimeStamp": "2026-12-05T11:59:30Z"},
        {"Id": "01/d", "State": 0, "Value": "nan", "TimeStamp": T}]},
        "GetValuesErrorResults": {"ErrorResult": [{"Id": "01/e", "Message": "TIMEOUT while reading"}, {"Id": "01/f", "Message": "weird"}]}})
    a, b, c, d = res.readings
    assert (a.value, a.state, a.sample_time) == (21.5, "0", T)
    assert (b.value, b.state, b.sample_time) == ("On", "7", None)           # text stays text; a missing time stays None
    assert (c.value, c.state, c.sample_time) == (1000.0, None, T)
    assert d.value == "nan"                                                  # not a finite number: normalize will drop it
    assert res.errors == (("01/e", "TIMEOUT"), ("01/f", "UNKNOWN"))          # vendor message text is never kept


def test_parse_values_handles_a_single_item_and_empty_sections():
    one = wire.parse_values({"GetValuesItems": {"ValueItem": {"Id": "01/a", "State": 0, "Value": "1", "TimeStamp": T}}})
    assert len(one.readings) == 1 and one.errors == ()
    assert wire.parse_values({}).readings == () and wire.parse_values({"GetValuesItems": None}).readings == ()


def test_parse_values_rejects_a_malformed_response():
    with pytest.raises(wire.WireShapeError):
        wire.parse_values([])
    with pytest.raises(wire.WireShapeError):
        wire.parse_values({"GetValuesItems": {"ValueItem": [{"State": 0}]}})


def test_a_naive_timestamp_is_not_made_aware():
    res = wire.parse_values({"GetValuesItems": {"ValueItem": [{"Id": "01/a", "State": 0, "Value": "1", "TimeStamp": datetime(2026, 12, 5, 11, 0)}]}})
    assert res.readings[0].sample_time.tzinfo is None


def test_parse_history():
    res = wire.parse_history({
        "GetHistoryResponseStatus": {"MoreDataAvailable": True, "MoreDataRef": "r", "TimeFrom": T, "TimeTo": T},
        "GetHistoryHistoryRecords": {"ValueItemId": "01/a", "Unit": "None", "Type": "Float", "List": {"HistoryRecord": [
            {"Value": "20.0", "State": 0, "TimeStamp": T}, {"Value": "x", "State": 3, "TimeStamp": None}]}}})
    assert res.value_item_id == "01/a" and res.unit is None and res.type == "Float"
    assert res.more_data_available is True and res.more_data_ref_present is True
    assert [(r.id, r.value, r.state, r.sample_time) for r in res.rows] == [("01/a", 20.0, "0", T), ("01/a", "x", "3", None)]
    empty = wire.parse_history({"GetHistoryHistoryRecords": {"ValueItemId": "01/a", "List": None}})
    assert empty.rows == () and empty.more_data_available is None and empty.more_data_ref_present is False
    with pytest.raises(wire.WireShapeError):
        wire.parse_history({"GetHistoryHistoryRecords": {"List": {"HistoryRecord": [{"Value": "1"}]}}})


ALARM = {"GetAlarmEventsResponseStatus": {"MoreDataAvailable": False, "LastUpdate": "2026-12-05T11:00:00Z", "NeedsRefresh": False},
         "GetAlarmEventsAlarmEvents": {"AlarmEvent": [
             {"ID": "ev-1", "SourceID": "01/src", "SourceName": "n", "Acknowledgeable": 1, "TimeStampOccurrence": T,
              "TimeStampTransition": T + timedelta(seconds=5), "Priority": 2, "State": 1, "Type": "Alarm", "Message": "text"}]}}


def test_parse_alarms_requires_an_explicit_event_time_choice_and_applies_it():
    with pytest.raises(TypeError):
        wire.parse_alarms(ALARM)                                              # no default: the WSDL does not say
    with pytest.raises(ValueError):
        wire.parse_alarms(ALARM, occurred_at_from="other")
    occ = wire.parse_alarms(ALARM, occurred_at_from="occurrence")
    tra = wire.parse_alarms(ALARM, occurred_at_from="transition")
    assert occ.alarms[0].occurred_at == T and tra.alarms[0].occurred_at == T + timedelta(seconds=5)
    a = occ.alarms[0]
    assert (a.alarm_id, a.source_id, a.transition, a.priority, a.text) == ("ev-1", "01/src", "1", "2", "text")
    assert occ.more_data_available is False and occ.needs_refresh is False and occ.last_update is not None


def test_parse_alarms_rejects_a_source_less_event():
    with pytest.raises(wire.WireShapeError):
        wire.parse_alarms({"GetAlarmEventsAlarmEvents": {"AlarmEvent": [{"ID": "x"}]}}, occurred_at_from="occurrence")


# ----------------------------------------------------------------------------- end to end through normalize (no Core)
def test_parsed_values_flow_into_normalize_and_unmapped_or_timeless_readings_drop():
    from connectors.ebo_ews.normalize import normalize_values
    mapping = approved_mapping()
    pid = mapping.points[0].point_external_id
    res = wire.parse_values({"GetValuesItems": {"ValueItem": [
        {"Id": pid, "State": 0, "Value": "20", "TimeStamp": None},
        {"Id": "01/not/mapped", "State": 0, "Value": "1", "TimeStamp": T}]}})
    out = normalize_values(res.readings, mapping, retrieved_at=NOW)
    assert out.records == [] and out.dropped["timestamp_unavailable"] == 1 and out.dropped["unmapped"] == 1
