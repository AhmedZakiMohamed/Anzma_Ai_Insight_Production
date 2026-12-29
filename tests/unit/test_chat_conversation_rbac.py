"""D3: restricted accounts can converse in CHAT_MODE=conversation, but never get more than the router chat gave them: the same
scoped tools, the same Authorization on every read, no data from outside their building/system pairs, and the same persona and
knowledge text as everyone (nothing tenant-specific reaches a prompt except the tool results the scope allowed)."""
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.boxes.chat import api  # noqa: E402
from app.boxes.chat.impl import conversation  # noqa: E402
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: E402
from app.boxes.model.api import ModelUnavailable  # noqa: E402
from fakes.analytics import FakeAnalytics  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402
from fakes.scripted_model import ScriptedModel, tool  # noqa: E402

SENTINEL = 777
DOORS_ONLY = Authorization(1, "d@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, "ACCESS_CONTROL"),))
TWO_BUILDINGS = Authorization(2, "t@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, "ACCESS_CONTROL"), Scope(8, "ACCESS_CONTROL")))
ALL = Authorization(3, "a@x", frozenset({"*"}), (Scope(None, None),))
DOOR_RESULT = {"tool": "doors.after_hours", "status": "COMPLETE", "complete": True, "total_rows": 1, "truncated": False,
               "limitations": [], "data_as_of": None, "limitation_codes": [], "limitation_details": [],
               "rows": [{"building_code": "B7", "asset_code": "D-1", "door": "North Door",
                         "evidence_refs": [{"event_id": 7, "source_event_id": "evt-7", "source_code": "reference"}]}]}
SENSITIVE = {"alert_records": (SENTINEL, [], None), "open_incident_count": SENTINEL, "open_incidents": [],
             "camera_status": {"as_of": "2026-12-22 10:00", "offline": [{"asset_name": "Secret Cam"}], "online": 0, "unknown": []}}


@pytest.fixture(autouse=True)
def _fresh():
    conversation._lexicon_cache.clear()


def chat(model, analytics=None, identity=None, use_llm_default=True):
    return api.chat_box(model, analytics or FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE), identity=identity or FakeIdentity(),
                        use_llm_default=use_llm_default, db_errors=(DbUnavailable,), mode="conversation")


def ask(message, **body):
    return api.ChatIn(message=message, **body)


def reads_of_data(analytics):
    return [c for c in analytics.calls if c[0].startswith("chat_reads.") and c[0] != "chat_reads.name_lexicon" or c[0] == "execute"]


def test_a_restricted_user_can_have_a_conversation_instead_of_a_403():
    model = ScriptedModel("Hello! I can help with door openings in your building. What would you like to check?")
    out = chat(model).answer(ask("hello"), authorization=DOORS_ONLY)
    assert out["grounding"]["mode"] == "clarification" and out["answer"].startswith("Hello!")
    assert [t["name"] for t in model.calls[0]["tools"]] == ["analyze_after_hours_doors", "rank_offline_devices"]


def test_the_persona_and_knowledge_text_is_identical_for_every_role():
    restricted, everyone = ScriptedModel("hi"), ScriptedModel("hi")
    chat(restricted).answer(ask("hello"), authorization=DOORS_ONLY)
    chat(everyone).answer(ask("hello"), authorization=ALL)
    assert restricted.calls[0]["messages"][0] == everyone.calls[0]["messages"][0]
    assert "B7" not in restricted.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize("tool_name", ["count_alerts", "list_open_incidents", "list_offline_cameras", "suggest_alert_actions"])
def test_a_tool_outside_the_scoped_set_is_denied_and_reads_nothing(tool_name):
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    model = ScriptedModel(tool(tool_name, **({"open_only": True} if tool_name == "count_alerts" else {})),
                          "That isn't available for your account, but I can look up after-hours door openings.")
    out = chat(model, analytics).answer(ask("How many alerts?", session_state={"last_alert_id": 5}), authorization=DOORS_ONLY)
    assert not reads_of_data(analytics)
    assert '"status":"denied"' in model.calls[1]["messages"][-1]["content"]
    assert str(SENTINEL) not in str(model.calls) + str(out) and "Secret Cam" not in str(model.calls) + str(out)


def test_a_denied_reply_that_invents_data_is_not_sent():
    out = chat(ScriptedModel(tool("count_alerts", open_only=True), "There are currently 777 open alerts.")).answer(
        ask("How many alerts?"), authorization=DOORS_ONLY)
    assert "777" not in out["answer"] and out["source"] == "DETERMINISTIC_ANALYTICS"
    assert out["answer"] == "This analysis is not available for the selected account scope." and out["data_sufficient"] is False


def test_scoped_analysis_runs_with_the_accounts_authorization_and_systems():
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    analytics.execute = mock.Mock(wraps=analytics.execute)
    model = ScriptedModel(tool("analyze_after_hours_doors", period="yesterday"), "I found 1 after-hours door opening at B7/North Door [E1].")
    out = chat(model, analytics, FakeIdentity(codes=["B7"])).answer(ask("Which doors opened after hours yesterday?", building_code="B7"), authorization=DOORS_ONLY)
    (call,) = analytics.execute.call_args_list
    assert call.kwargs["authorization"] is DOORS_ONLY and call.kwargs["systems"] == ["ACCESS_CONTROL"] and call.kwargs["building_code"] == "B7"
    assert out["grounding"]["mode"] == "verified"


def test_an_analysis_the_role_has_no_system_for_is_denied_before_any_read():
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    out = chat(ScriptedModel(tool("rank_offline_devices", period="today"), "Offline rankings aren't available for your account."),
               analytics).answer(ask("Which devices went offline most today?", building_code="B7"), authorization=DOORS_ONLY)
    assert not reads_of_data(analytics) and out["grounding"]["mode"] == "general"


def test_one_authorized_building_is_selected_automatically():
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    model = ScriptedModel(tool("analyze_after_hours_doors", period="today"), "I found 1 after-hours door opening [E1].")
    chat(model, analytics, FakeIdentity(codes=["B7"])).answer(ask("doors after hours today"), authorization=DOORS_ONLY)
    (call,) = [c for c in analytics.calls if c[0] == "execute"]
    assert call[2]["building_code"] == "B7"


def test_several_authorized_buildings_must_be_chosen_by_the_user():
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    model = ScriptedModel(tool("analyze_after_hours_doors", period="today"), "Which building do you mean: B7 or B8?")
    out = chat(model, analytics, FakeIdentity(codes=["B7", "B8"])).answer(ask("doors after hours today"), authorization=TWO_BUILDINGS)
    assert not [c for c in analytics.calls if c[0] == "execute"] and out["grounding"]["mode"] == "clarification"
    assert '"missing":["building"]' in model.calls[1]["messages"][-1]["content"]


def test_scope_denied_by_the_analytics_box_is_not_confirmed_or_denied_to_the_model():
    from app.boxes.chat.impl import answers
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    analytics.execute = mock.Mock(side_effect=PermissionError("outside"))
    model = ScriptedModel(tool("analyze_after_hours_doors", period="today"), "That analysis isn't available for your account.")
    out = chat(model, analytics, FakeIdentity(codes=["B7", "B8"])).answer(ask("doors after hours today", building_code="B8"), authorization=DOORS_ONLY)
    payload = model.calls[1]["messages"][-1]["content"]
    assert '"status":"denied"' in payload and "outside" not in payload and out["grounding"]["mode"] == "general"
    assert answers.SCOPE_DENIED["en"] not in payload


def test_model_down_for_a_restricted_user_keeps_the_scoped_deterministic_path():
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
    out = chat(ScriptedModel(ModelUnavailable()), analytics).answer(
        ask("Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?", building_code="B7"), authorization=DOORS_ONLY)
    (call,) = [c for c in analytics.calls if c[0] == "execute"]
    assert call[2]["systems"] == ["ACCESS_CONTROL"] and "language model was unavailable" in out["answer"]


def test_a_restricted_question_no_scoped_tool_answers_gets_a_friendly_message_not_an_error():
    for kwargs in ({"use_llm": False}, {}):
        model = ScriptedModel(ModelUnavailable())
        out = chat(model).answer(ask("How many open alerts are there?", **kwargs), authorization=DOORS_ONLY)
        assert out["source"] == "RULES" and "outside what I can answer" in out["answer"] and str(SENTINEL) not in str(out)


def test_unrestricted_accounts_keep_every_tool():
    model = ScriptedModel("hi")
    chat(model).answer(ask("hello"), authorization=ALL)
    assert len(model.calls[0]["tools"]) == 12


def test_unknown_and_forbidden_building_codes_get_the_same_refusal():
    """Security review: the router gateway answered both with one 403; conversation mode must not become an oracle for building codes."""
    replies = []
    for code in ("B8", "NOPE-123"):
        analytics = FakeAnalytics(DOOR_RESULT, chat_reads=SENSITIVE)
        model = ScriptedModel(tool("analyze_after_hours_doors", period="today"), "That isn't available for your account.")
        out = chat(model, analytics, FakeIdentity(codes=["B7"])).answer(ask("doors after hours today", building_code=code), authorization=DOORS_ONLY)
        assert not [c for c in analytics.calls if c[0] == "execute"]
        replies.append((model.calls[1]["messages"][-1]["content"], out["answer"], out["grounding"]["mode"]))
    assert replies[0] == replies[1] and '"status":"denied"' in replies[0][0]
