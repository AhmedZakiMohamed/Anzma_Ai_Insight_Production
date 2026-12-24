"""Phase 1 closure (owner decision 2026-12-23): /chat needs chat.use; every operational read ALSO needs the permission and
data scope of the platform page that shows the same data. Both chat modes."""
from datetime import datetime, timezone

import pytest

from app.boxes.chat import api
from app.boxes.chat.impl import access, conversation, tool_outcomes
from app.boxes.db.api import DbUnavailable
from app.boxes.identity.impl.rbac import Authorization, Scope
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.identity import FakeIdentity
from tests.fakes.scripted_model import ScriptedModel, tool
from tests.unit.test_rbac_unmapped_unknown_building import _call

SECRET = "SECRETNAME"
ROW = {"id": 11, "severity": "critical", "status": "open", "title": SECRET, "asset_name": SECRET, "zone": SECRET,
       "system": "HVAC", "first_ts": "2026-11-16 09:10", "last_ts": "2026-11-16 09:40", "incident_id": None}
READS = {"alert_records": (1, [ROW], None),
         "open_incidents": [{"incident_id": 5, "severity": "warning", "status": "open", "title": SECRET,
                             "first_ts": "x", "last_ts": "x", "alert_ids": [11]}], "open_incident_count": 1,
         "metric_latest": ({"asset_name": SECRET, "unit": "C", "value": 23.4, "ts": datetime.now(timezone.utc)}, "ok"),
         "camera_status": {"as_of": "2026-11-16 10:00", "offline": [{"asset_name": SECRET}], "online": 1, "unknown": []}}
QUESTIONS = {"How many open alerts are there?": "alerts.view", "Show the latest alerts": "alerts.view",
             "Show me the open incidents": "incidents.view", "Are any cameras offline right now?": "equipment.view",
             "What is the temperature in the server room?": "equipment.view",
             "كم عدد التنبيهات المفتوحة؟": "alerts.view"}
PAGE_PERMISSIONS = {"alerts.view", "incidents.view", "equipment.view", "analytics.run", "dashboard.view", "alerts.explain"}


def user(*permissions, scopes=(Scope(None, None),)):
    return Authorization(9, "custom@x", frozenset({"chat.use", *permissions}), tuple(scopes))


def ask(message, authorization, mode="router"):
    analytics = FakeAnalytics(chat_reads=READS)
    box = api.chat_box(None, analytics, identity=FakeIdentity(), use_llm_default=False, db_errors=(DbUnavailable,), mode=mode)
    out = box.answer(api.ChatIn(message=message), authorization=authorization)
    read = [c[0] for c in analytics.calls if c[0].startswith("chat_reads.")
            and c[0] not in ("chat_reads.name_lexicon", "chat_reads.data_freshness")]
    return out, read


@pytest.mark.parametrize("message", QUESTIONS)
def test_chat_use_alone_reads_nothing(message):
    out, read = ask(message, user())
    assert SECRET not in out["answer"] and "23.4" not in out["answer"] and not read


@pytest.mark.parametrize("message,needed", QUESTIONS.items())
def test_every_other_permission_is_not_enough(message, needed):
    out, read = ask(message, user(*(PAGE_PERMISSIONS - {needed})))
    assert SECRET not in out["answer"] and "23.4" not in out["answer"] and not read


@pytest.mark.parametrize("message,needed", QUESTIONS.items())
def test_the_page_permission_allows_the_same_question(message, needed):
    out, read = ask(message, user(needed))
    assert read and (SECRET in out["answer"] or "1" in out["answer"])


@pytest.mark.parametrize("tool", access.TOOL_PERMISSIONS)
def test_conversation_offers_and_runs_no_tool_without_its_permissions(tool):
    none = user()
    assert not tool_outcomes.may_use(none, tool) and tool_outcomes.tools_for(none) == []
    assert tool_outcomes.may_use(user(*access.TOOL_PERMISSIONS[tool]), tool)
    assert tool_outcomes.may_use(None, tool)


DOOR_RESULT = {"tool": "doors.after_hours", "status": "COMPLETE", "complete": True, "total_rows": 1, "truncated": False,
               "limitations": [], "data_as_of": None, "limitation_codes": [], "limitation_details": [],
               "rows": [{"building_code": "B7", "asset_code": "D-1", "door": SECRET, "device": SECRET, "offline_incidents": 4,
                         "evidence_refs": [{"event_id": 7, "source_event_id": "e", "source_code": "reference"}]}]}
SCOPED_TOOLS = [("Which doors opened after hours from 2026-11-01 to 2026-11-07?", "analyze_after_hours_doors",
                 "ACCESS_CONTROL", ["ACCESS_CONTROL"]),
                ("Which devices went offline most from 2026-11-01 to 2026-11-07?", "rank_offline_devices", "CCTV", ["CCTV"])]


@pytest.mark.parametrize("mode", ["router", "conversation-no-model", "conversation"])
@pytest.mark.parametrize("message,name,system,systems", SCOPED_TOOLS)
@pytest.mark.parametrize("permitted", [True, False])
def test_a_restricted_account_runs_its_scoped_tools_only_with_analytics_run(mode, message, name, system, systems, permitted):
    conversation._lexicon_cache.clear()
    who = user(*(["analytics.run"] if permitted else PAGE_PERMISSIONS - {"analytics.run"}), scopes=(Scope(7, system),))
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=READS)
    model = ScriptedModel(tool(name), "Here is what I found.") if mode == "conversation" else None
    box = api.chat_box(model, analytics, identity=FakeIdentity(codes=["B7"]), use_llm_default=model is not None,
                       db_errors=(DbUnavailable,), mode="router" if mode == "router" else "conversation")
    out = box.answer(api.ChatIn(message=message), authorization=who,
                     scoped_systems=systems if mode == "router" else None)
    runs = [c for c in analytics.calls if c[0] == "execute"]
    if permitted:
        assert len(runs) == 1 and runs[0][2]["systems"] == systems
        assert SECRET in out["answer"]
    else:
        assert not runs and SECRET not in out["answer"]


@pytest.mark.parametrize("name", access.TOOL_PERMISSIONS)
def test_a_model_asking_for_a_tool_the_account_may_not_use_gets_no_data(name):
    conversation._lexicon_cache.clear()
    analytics = FakeAnalytics(DOOR_RESULT, chat_reads=READS)
    args = {"get_latest_reading": {"metric": "temperature", "target": "server room"}}.get(name, {})
    model = ScriptedModel(tool(name, **args), "That is not available for your account.")
    box = api.chat_box(model, analytics, identity=FakeIdentity(), use_llm_default=True, db_errors=(DbUnavailable,),
                       mode="conversation")
    out = box.answer(api.ChatIn(message="Show me what you have on the server room temperature", session_state={"last_alert_id": 11}),
                     authorization=user())
    assert SECRET not in out["answer"] and SECRET not in str(model.calls) and "23.4" not in out["answer"]
    assert not [c for c in analytics.calls if c[0] == "execute" or (c[0].startswith("chat_reads.")
                and c[0] not in ("chat_reads.name_lexicon", "chat_reads.data_freshness"))]


@pytest.mark.parametrize("mode", ["router", "conversation"])
@pytest.mark.parametrize("permitted", [False, True])
def test_over_http_a_custom_all_scope_role_reads_through_chat_only_what_its_pages_show(mode, permitted, monkeypatch):
    """The real middleware loads the role from (fake) rows and narrows it to chat.use, then the real Chat box answers."""
    from app import main

    monkeypatch.setenv("CHAT_MODE", mode)
    analytics = FakeAnalytics(chat_reads=READS)
    chat_box = main.container.chat
    for attribute, value in (("analytics", analytics), ("mode", mode), ("use_llm_default", False)):
        monkeypatch.setattr(chat_box, attribute, value)
    grants = [("chat.use", None, None)] + ([("alerts.view", None, None)] if permitted else [])
    response, _ = _call("POST", "/chat", grants, {"message": "Show the latest alerts"})
    assert response.status_code == 200, response.text
    assert (SECRET in response.text) is permitted


def test_the_permission_scope_only_narrows():
    by_role = {"chat.use": (Scope(None, None),), "alerts.view": (Scope(None, "HVAC"),)}   # a second role: HVAC alerts only
    who = Authorization(9, "c@x", frozenset(by_role), (Scope(None, None),), permission_scopes=by_role)
    assert access.scoped(who, ("alerts.view",)).scopes == (Scope(None, "HVAC"),)
    assert not access.may_read_all(who, ("alerts.view",))                # chat cannot filter alerts, so it refuses
    building = user("analytics.run", scopes=(Scope(7, None),))
    assert access.scoped(building, ("analytics.run",)) is building
    other = Authorization(9, "c@x", frozenset(by_role), (Scope(7, None),),
                          permission_scopes={**by_role, "alerts.view": (Scope(8, None),)})
    assert access.scoped(other, ("alerts.view",)) is None                # disjoint buildings: no access
