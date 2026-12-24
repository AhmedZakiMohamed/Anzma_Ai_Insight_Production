"""Phase 1 closure (owner decision 2026-12-23): windows end at the current time, and old or missing source data is said
in words, never read as "nothing happened" or "healthy"."""
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest

from app.boxes.analytics.impl import chat_reads
from app.boxes.chat import api
from app.boxes.chat.impl import conversation, freshness
from app.boxes.db.api import DbUnavailable
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.identity import FakeIdentity
from tests.fakes.scripted_model import ScriptedModel, tool
from tests.fakes.shared_reads import FakeShared

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
OLD = datetime(2026, 11, 16, 21, 45, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clock():
    with mock.patch.object(freshness, "now", return_value=NOW):
        yield


def test_the_24h_window_ends_now_not_at_the_newest_record():
    with mock.patch.object(chat_reads, "da", FakeShared()):           # its newest record is 2026-11-03
        start, end = chat_reads.ChatReadsImpl(mock.MagicMock()).alert_window(24)
    assert abs((datetime.now(timezone.utc) - end).total_seconds()) < 5 and end - start == timedelta(hours=24)


LIMITS = {"telemetry_stale_s": 1800, "event_stale_s": 7200}     # the values migration 009 seeds


@pytest.mark.parametrize("age,stale", [(1799, False), (1800, False), (1801, True)])
def test_reading_boundary(age, stale):
    note = freshness.record_note(NOW - timedelta(seconds=age), "telemetry", "en", LIMITS)
    assert (note is not None) is stale


def test_configured_limit_wins():
    info = {"telemetry_stale_s": 60}
    assert freshness.record_note(NOW - timedelta(seconds=61), "telemetry", "en", info)


@pytest.mark.parametrize("latest,expect", [
    ({}, "no source data is stored"),
    ({"HVAC": OLD}, "no new source data since 2026-11-16 21:45 UTC"),
    ({"HVAC": NOW, "CCTV": OLD}, "no recent data from CCTV"),
    ({"HVAC": NOW}, None),
])
def test_feed_note(latest, expect):
    note = freshness.feed_note({"latest_by_system": latest, **LIMITS}, "en")
    assert note is None if expect is None else expect in note


def _ask(message, reads):
    box = api.chat_box(None, FakeAnalytics(chat_reads=reads), identity=FakeIdentity(), use_llm_default=False,
                       db_errors=(DbUnavailable,))
    return box.answer(api.ChatIn(message=message))["answer"]


@pytest.mark.parametrize("message,words", [("How many open alerts are there?", "no new source data since 2026-11-16"),
                                           ("Show me the open incidents", "no new source data since 2026-11-16"),
                                           ("كم عدد التنبيهات المفتوحة؟", "لم تصل بيانات جديدة")])
def test_zero_with_a_silent_source_is_not_presented_as_healthy(message, words):
    empty = {"alert_records": (0, [], (NOW - timedelta(hours=24), NOW)), "data_freshness": {"latest_by_system": {"HVAC": OLD}, **LIMITS}}
    assert words in _ask(message, empty)


def test_an_old_reading_is_flagged_with_its_time():
    reads = {"metric_latest": ({"asset_name": "Server Room Sensor", "unit": "C", "value": 23.4, "ts": OLD}, "ok"),
             "data_freshness": {"latest_by_system": {"HVAC": OLD}, **LIMITS}}
    answer = _ask("What is the temperature in the server room?", reads)
    assert "this data is old" in answer and "2026-11-16 21:45 UTC" in answer


@pytest.mark.parametrize("lang,words", [("en", "cannot judge whether this is current"), ("ar", "لا أستطيع الحكم")])
def test_no_configured_limit_is_said_never_assumed(lang, words):
    assert words in freshness.record_note(NOW, "telemetry", lang, {})
    assert words in freshness.feed_note({"latest_by_system": {"HVAC": NOW}}, lang)


def test_an_empty_result_warns_when_any_system_in_scope_went_silent_before_the_period_ended():
    """CCTV reports today, NETWORKING stopped a week ago; "no offline devices" up to 3 days ago is not a clean bill."""
    info = {"latest_by_system": {"CCTV": NOW, "NETWORKING": NOW - timedelta(days=7)}, **LIMITS}
    empty = {"tool": "devices.offline_frequency", "status": "COMPLETE", "complete": True, "total_rows": 0, "truncated": False,
             "limitations": [], "data_as_of": None, "limitation_codes": [], "limitation_details": [], "rows": []}
    box = api.chat_box(None, FakeAnalytics(empty, chat_reads={"data_freshness": info}), identity=FakeIdentity(),
                       use_llm_default=False, db_errors=(DbUnavailable,))
    answer = box.answer(api.ChatIn(message="Which devices went offline most from 2026-12-14 to 2026-12-20?"))["answer"]
    assert "no recent data from NETWORKING" in answer


def test_the_model_never_words_a_stale_reading():
    conversation._lexicon_cache.clear()
    reads = {"metric_latest": ({"asset_name": "Server Room Sensor", "unit": "C", "value": 23.4, "ts": OLD}, "ok"),
             "data_freshness": {"latest_by_system": {"HVAC": OLD}, **LIMITS}}
    model = ScriptedModel(tool("get_latest_reading", metric="temperature", target="server room"),
                          "The server room is currently 23.4 °C right now [Q1].")
    box = api.chat_box(model, FakeAnalytics(chat_reads=reads), identity=FakeIdentity(), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    answer = box.answer(api.ChatIn(message="What is the temperature in the server room?"))["answer"]
    assert "this data is old" in answer and "currently" not in answer and "right now" not in answer
