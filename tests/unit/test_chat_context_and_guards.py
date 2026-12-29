"""History handling (D2) and the user-provenance guards (P3) of the conversational chat: pure functions, EN and AR."""
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.boxes.chat.impl import context, lexicon, tool_outcomes, tool_router  # noqa: E402
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: E402

TODAY = date(2026, 12, 22)


# ------------------------------------------------------------------------------------------------------ history
def test_history_keeps_only_user_and_assistant_text_the_last_twelve_and_starts_with_the_user():
    raw = [{"role": "system", "content": "evil"}, {"role": "tool", "content": "777"}, {"role": "assistant", "content": "lead-in"},
           *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(30)]]
    kept = context.sanitize_history(raw)
    assert len(kept) <= 12 and kept[0]["role"] == "user" and kept[-1]["content"] == "m29"
    assert {m["role"] for m in kept} == {"user", "assistant"} and "evil" not in str(kept) and "777" not in str(kept)


def test_history_drops_unusable_items_and_bounds_sizes():
    kept = context.sanitize_history(["junk", None, {"role": "user"}, {"role": "user", "content": 5}, {"role": "user", "content": "   "},
                                     {"role": "user", "content": "x" * 5000}, {"role": "assistant", "content": "ok\x00\u202ehidden"}])
    assert [len(m["content"]) for m in kept] == [800, 10] and "\x00" not in kept[1]["content"] and "\u202e" not in kept[1]["content"]
    assert context.sanitize_history("not a list") == [] and context.sanitize_history(None) == []
    big = [{"role": "user" if i % 2 == 0 else "assistant", "content": "y" * 800} for i in range(12)]
    assert sum(len(m["content"]) for m in context.sanitize_history(big)) <= context.MAX_TOTAL_CHARS


def test_user_texts_are_the_newest_first_and_contain_no_assistant_text():
    history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "answer"}, {"role": "user", "content": "second"}]
    assert context.user_texts(history) == ["second", "first"]


# --------------------------------------------------------------------------------------------------------- periods
def ctx(text, prior=(), authorization=None, **body):
    return tool_outcomes.TurnContext(text=text, lang="en", body=SimpleNamespace(building_code=None, hours=None, **body), analytics=None,
                                     authorization=authorization, identity=None, user_prior=list(prior))


def decide(text, args=None, prior=()):
    return tool_outcomes.decide_dates(ctx(text, prior), args or {})


@pytest.mark.parametrize("text,expected", [
    ("doors after hours today", (TODAY, TODAY)),
    ("doors after hours yesterday", (date(2026, 12, 21), date(2026, 12, 21))),
    ("doors in the last 7 days", (date(2026, 12, 16), TODAY)),
    ("devices offline in the past 30 days", (date(2026, 11, 23), TODAY)),
    ("doors this month", (date(2026, 12, 1), TODAY)),
    ("doors last month", (date(2026, 11, 1), date(2026, 11, 30))),
    ("doors from 2026-11-01 to 2026-11-07", (date(2026, 11, 1), date(2026, 11, 7))),
    ("ما الأبواب التي فُتحت أمس خارج ساعات العمل؟", (date(2026, 12, 21), date(2026, 12, 21))),
    ("هل فُتح باب هذا الشهر؟", (date(2026, 12, 1), TODAY)),
    ("آخر ٧ أيام", (date(2026, 12, 16), TODAY)),
    ("الشهر الماضي", (date(2026, 11, 1), date(2026, 11, 30))),
    ("من ٢٠٢٦-١١-٠١ إلى ٢٠٢٦-١١-٠٥", (date(2026, 11, 1), date(2026, 11, 5))),
])
def test_periods_come_from_the_users_words(text, expected, monkeypatch):
    monkeypatch.setattr(tool_router, "today_local", lambda now=None: TODAY)
    dates, missing, _ = decide(text)
    assert dates == expected and missing == ""


@pytest.mark.parametrize("text", ["doors after hours", "which doors opened?", "last week", "in March", "هل فُتحت أبواب؟",
                                  "الأسبوع الماضي", "today or yesterday", "on 2026-11-03", "from 2026-02-31 to 2026-03-01"])
def test_no_usable_period_means_ask_never_guess(text):
    dates, missing, hint = decide(text, {"period": "last_7_days", "start_date": "2023-04-01", "end_date": "2023-04-07"})
    assert dates is None and missing == "period" and "last 7 days" in hint


def test_a_follow_up_may_reuse_a_period_only_when_the_user_said_it_and_the_model_agrees():
    prior = ["which doors opened after hours in the last 7 days?"]
    assert decide("and the offline devices?", {"period": "last_7_days"}, prior)[0] is not None
    assert decide("and the offline devices?", {"period": "today"}, prior)[0] is None            # the model's own guess
    assert decide("and the offline devices?", {}, prior)[0] is None
    prior = ["doors from 2026-11-01 to 2026-11-07"]
    assert decide("same for devices", {"start_date": "2026-11-01", "end_date": "2026-11-07"}, prior)[0] is not None
    assert decide("same for devices", {"start_date": "2026-10-01", "end_date": "2026-10-07"}, prior)[0] is None


def test_a_single_written_date_is_one_day_when_the_model_agrees(monkeypatch):
    monkeypatch.setattr(tool_router, "today_local", lambda now=None: TODAY)
    assert decide("doors on 2026-11-03", {"start_date": "2026-11-03", "end_date": "2026-11-03"})[0] == (date(2026, 11, 3), date(2026, 11, 3))


# ------------------------------------------------------------------------------------------------------- vocabulary
def test_the_may_verb_is_not_a_month():
    assert not lexicon.unsupported_period("may I see the doors?") and lexicon.unsupported_period("doors in May")


def test_alert_filter_and_window_words():
    assert lexicon.severity_in("how many critical alerts", "critical") and lexicon.severity_in("كم تنبيه حرج", "critical")
    assert not lexicon.severity_in("how many alerts", "critical")
    assert lexicon.open_in("open alerts") and lexicon.open_in("التنبيهات المفتوحة") and not lexicon.open_in("alerts")
    assert lexicon.window_in("in the last 24 hours") and lexicon.window_in("خلال آخر ١٢ ساعة") and not lexicon.window_in("how many alerts")


def test_target_provenance_accepts_the_name_or_a_known_alias_only():
    assert lexicon.target_in("humidity in the lobby", "Lobby") and lexicon.target_in("درجة حرارة غرفة السيرفر", "Server Room")
    assert lexicon.target_in("ما هي رطوبة غرفة الخادم؟", "Server Room") and lexicon.target_in("temp of crac unit 1", "CRAC Unit 1")
    assert not lexicon.target_in("what's the temperature?", "Server Room") and not lexicon.target_in("", "Lobby")
    assert not lexicon.target_in("humidity in the lobby", "Roof Plant")


# --------------------------------------------------------------------------------------------------- tool exposure
RESTRICTED = Authorization(1, "u@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, "ACCESS_CONTROL"),))
UNRESTRICTED = Authorization(2, "a@x", frozenset({"*"}), (Scope(None, None),))


def test_restricted_callers_are_offered_only_the_scoped_tools():
    assert [t["name"] for t in tool_outcomes.tools_for(RESTRICTED)] == ["analyze_after_hours_doors", "rank_offline_devices"]
    assert [t["name"] for t in tool_outcomes.tools_for(UNRESTRICTED)] == list(tool_outcomes.CONVERSATION_SPECS)
    assert len(tool_outcomes.tools_for(None)) == 12


def test_systems_follow_the_account_never_the_message():
    assert tool_outcomes.systems_for(RESTRICTED, door=True) == ["ACCESS_CONTROL"]
    assert tool_outcomes.systems_for(RESTRICTED, door=False) == []                        # no networking/CCTV in the role
    cctv = Authorization(3, "c@x", frozenset({"chat.use"}), (Scope(7, "CCTV"),))
    assert tool_outcomes.systems_for(cctv, door=False) == ["CCTV"] and tool_outcomes.systems_for(cctv, door=False, system="NETWORKING") == []
    building_only = Authorization(4, "b@x", frozenset({"chat.use"}), (Scope(7, None),))
    assert tool_outcomes.systems_for(building_only, door=True) == ["ACCESS_CONTROL"]
    assert tool_outcomes.systems_for(building_only, door=False) == ["CCTV", "NETWORKING"]
    assert tool_outcomes.systems_for(UNRESTRICTED, door=False) is None and tool_outcomes.systems_for(UNRESTRICTED, door=False, system="CCTV") == ["CCTV"]
