"""Phase 2 wave A1: equipment status in chat states exactly what the Equipment page's service returns."""
from datetime import datetime, timedelta, timezone

import pytest

from app.boxes.analytics.api import AnalyticsAuthorizationError
from app.boxes.chat import api
from app.boxes.chat.impl import control_policy, conversation, equipment_status, tool_outcomes
from app.boxes.db.api import DbUnavailable
from app.boxes.identity.impl.rbac import Authorization, Scope
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.identity import FakeIdentity
from tests.fakes.scripted_model import ScriptedModel, tool

END = datetime(2026, 11, 16, 21, 45, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _fresh_name_cache():
    """The verifier caches asset names by id(analytics); a new fake can reuse a discarded one's id and inherit its names."""
    conversation._lexicon_cache.clear()


def asset(name, zone, system, status, reason, seen=END):
    return {"asset_id": 1, "name": name, "zone": zone, "system": system, "building": "HQ", "floor": "1", "status": status,
            "reason": reason, "last_seen": seen}


ITEMS = [asset("CRAC Unit 1", "Cold Aisle A", "HVAC", "CRITICAL", "1 active critical condition(s)"),
         asset("Air Handler 1", "Roof Plant", "HVAC", "OK", "No warning or critical events"),
         asset("Lobby Camera", "Lobby", "CCTV", "UNKNOWN", "No telemetry or events have ever been recorded", None),
         asset("Control Room Camera", "Control Room", "CCTV", "WARNING", "No telemetry or heartbeat received in the window")]
STALE = {"latest_by_system": {"HVAC": END, "CCTV": END}, "telemetry_stale_s": 1800, "event_stale_s": 7200}


class Health(FakeAnalytics):
    def __init__(self, items=ITEMS, error=None, freshness=STALE):
        super().__init__(chat_reads={"data_freshness": freshness, "name_lexicon": [i["name"] for i in items]})
        self.items, self.error, self.asked = items, error, []

    def equipment_health(self, hours, *, system_code=None, building_code=None, authorization=None):
        self.asked.append((hours, system_code, building_code, authorization))
        if self.error:
            raise self.error
        rows = [i for i in self.items if system_code in (None, i["system"])]
        return {"start": END - timedelta(hours=hours), "last": END, "items": rows}


def ask(message, authorization=None, analytics=None, codes=("HQ",), **arguments):
    analytics = analytics or Health()
    model = ScriptedModel(tool(equipment_status.TOOL, **arguments), "Everything is running perfectly right now.")
    box = api.chat_box(model, analytics, identity=FakeIdentity(codes=codes), use_llm_default=True, db_errors=(DbUnavailable,), mode="conversation")
    return box.answer(api.ChatIn(message=message), authorization=authorization), analytics


def user(*permissions, scopes=(Scope(None, None),)):
    return Authorization(9, "custom@x", frozenset({"chat.use", *permissions}), tuple(scopes))


def test_one_asset_is_the_service_status_reason_and_window_written_by_code():
    out, analytics = ask("What state is CRAC Unit 1 in?", target="CRAC Unit 1")
    assert "CRAC Unit 1 (HVAC, Cold Aisle A): Critical - 1 active critical condition(s)" in out["answer"]
    assert "2026-11-15 21:45 UTC to 2026-11-16 21:45 UTC" in out["answer"] and analytics.asked[0][:2] == (24, None)
    assert "Warning: no new source data since 2026-11-16 21:45 UTC" in out["answer"]        # old data is said to be old
    assert "running perfectly" not in out["answer"]                                          # the model words nothing
    assert [s["ref"] for s in out["sources"]] == ["S1", "S2"]


def test_a_system_question_counts_every_status_and_lists_what_is_not_ok():
    out, analytics = ask("Any problems with the HVAC equipment?", system="HVAC")
    assert analytics.asked[0][1] == "HVAC" and "2 assets: 1 Critical, 1 Normal" in out["answer"]
    assert "CRAC Unit 1" in out["answer"] and "Air Handler 1" not in out["answer"]


def test_unknown_and_silent_are_never_worded_as_working():
    out, _ = ask("Show the equipment status")
    assert "1 Unknown" in out["answer"] and "Lobby Camera (CCTV, Lobby): Unknown" in out["answer"] and "no data recorded" in out["answer"]


def test_arabic_reply_keeps_stored_names_and_translates_status_and_reason():
    out, _ = ask("ما حالة CRAC Unit 1؟", target="CRAC Unit 1")
    assert "CRAC Unit 1 (التكييف, Cold Aisle A): حرج - حالات حرجة نشطة: 1" in out["answer"] and "تنبيه:" in out["answer"]


@pytest.mark.parametrize("message,arguments,hours,system", [
    ("Show the equipment status", {"hours": 72}, 24, None),                  # a window nobody asked for is ignored
    ("Equipment status for the last 48 hours", {"hours": 48}, 48, None),
    ("Show the equipment status", {"system": "HVAC"}, 24, None)])            # a system nobody named is ignored
def test_only_what_the_user_said_narrows_the_read(message, arguments, hours, system):
    _, analytics = ask(message, **arguments)
    assert analytics.asked[0][:2] == (hours, system)


def test_a_name_the_user_did_not_write_is_not_looked_up():
    out, analytics = ask("Show me the equipment status", target="CRAC Unit 1")
    assert not analytics.asked and "CRAC Unit 1" not in out["answer"]


def test_a_part_of_several_names_asks_which_one():
    out, _ = ask("What state is the camera in?", target="camera")
    assert "Which one do you mean?" in out["answer"] and "Critical" not in out["answer"]


def test_a_name_outside_the_callers_data_reads_like_an_unknown_one():
    out, _ = ask("What state is Secret Pump in?", target="Secret Pump")
    assert "couldn't match that name" in out["answer"] and "as the Equipment page shows it" in out["answer"] and not out["sources"]


@pytest.mark.parametrize("permissions", [(), ("alerts.view", "analytics.run", "dashboard.view")])
def test_without_equipment_view_nothing_is_read(permissions):
    who = user(*permissions)
    assert equipment_status.TOOL not in [t["name"] for t in tool_outcomes.tools_for(who)]
    out, analytics = ask("What state is CRAC Unit 1 in?", who, target="CRAC Unit 1")
    assert not analytics.asked and "Critical" not in out["answer"]


def test_a_narrowed_account_passes_its_own_scope_to_the_service():
    who = user("equipment.view", scopes=(Scope(1, "HVAC"),))
    assert equipment_status.TOOL in [t["name"] for t in tool_outcomes.tools_for(who)]
    _, analytics = ask("What state is CRAC Unit 1 in?", who, target="CRAC Unit 1")
    hours, system, building, authorization = analytics.asked[0]
    assert authorization.scopes == who.scopes and building == "HQ"      # the account's only building


def test_a_scope_the_service_refuses_reveals_nothing():
    analytics = Health(error=AnalyticsAuthorizationError("ANALYSIS_SCOPE_DENIED", "no"))
    out, _ = ask("What state is CRAC Unit 1 in?", user("equipment.view", scopes=(Scope(1, "CCTV"),)), analytics, target="CRAC Unit 1")
    assert "CRAC Unit 1" not in out["answer"] and "Critical" not in out["answer"] and not out["sources"]


@pytest.mark.parametrize("arguments", [{"sql": "x"}, {"hours": 500}, {"system": "PLUMBING"}, {"target": "a%"}])
def test_arguments_are_closed(arguments):
    _, analytics = ask("Show the equipment status", **arguments)
    assert not analytics.asked


@pytest.mark.parametrize("question", ["What state is CRAC Unit 1 in?", "Any HVAC equipment with problems?", "Is the chiller working?",
                                      "Which assets are in the Server Room?", "إيه حالة أجهزة الـ HVAC؟", "حالة المضخة ايه؟"])
def test_status_questions_are_not_control_requests(question):
    assert not control_policy.is_control_request(question)


@pytest.mark.parametrize("message,system", [("Show me the equipment status", None), ("اعرض حالة الأجهزة", None), ("فيه مشاكل في أي جهاز؟", None),
                                            ("Any problems with the HVAC equipment?", "HVAC")])
def test_a_request_about_all_equipment_is_answered_even_when_the_model_asks_which_one(message, system):
    analytics = Health()
    box = api.chat_box(ScriptedModel("Which asset do you mean?"), analytics, identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    out = box.answer(api.ChatIn(message=message))
    assert analytics.asked and analytics.asked[0][1] == system and "[S1]" in out["answer"]


def test_code_does_not_route_an_account_that_may_not_use_the_tool():
    analytics = Health()
    box = api.chat_box(ScriptedModel("I cannot show that."), analytics, identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    box.answer(api.ChatIn(message="Show me the equipment status"), authorization=user())
    assert not analytics.asked


# ---- Arabic routing: decided by code, with no routing call to the model
NAMES = [i["name"] for i in ITEMS] + [i["zone"] for i in ITEMS] + ["North Door"]


@pytest.mark.parametrize("message", ["في حاجة حرجة في الأجهزة؟", "هل توجد أجهزة في حالة تحذير؟", "طمني على المعدات", "وضع CRAC Unit 1 إيه؟",
                                     "المكيفات شغالة؟", "اجهزتنا عاملة ايه", "ما وضع أنظمة التبريد؟", "حالة الكاميرات",
                                     "كل حاجه تمام في المبنى؟", "التكيف بتاع السيرفر روم عامل اي", "هو في حاجه بايظه؟",
                                     "ممكن تطمني على باب اللوبي الشمالي؟", "الأكسس كنترول وضعه ايه", "شوف كده اوضة السيرفر فيها اي جهاز تعبان",
                                     "أرجو التحقق من سلامة North Door", "أود الاطمئنان على أجهزة السطح", "ما مدى سلامة أنظمة الشبكات؟"])
def test_arabic_status_questions_are_recognised(message):
    assert equipment_status.is_status_question(message, NAMES)


@pytest.mark.parametrize("message", ["فيه تنبيهات على الأجهزة؟", "اعرض الحوادث المفتوحة", "درجة حرارة CRAC Unit 1 كام؟", "هل الكاميرات شغالة؟",
                                     "أكتر أجهزة فصلت الأسبوع ده", "الأبواب اللي اتفتحت بعد الشغل", "يعني ايه أجهزة التكييف؟",
                                     "ازاي أصلح عطل في المكيف؟", "ازيك عامل ايه", "الحمد لله تمام",
                                     "كيف يعمل نظام التحكم في الدخول؟", "كل حاجه تمام", "طمني عليك"])
def test_other_arabic_messages_are_not_status_questions(message):
    assert not equipment_status.is_status_question(message, NAMES)


@pytest.mark.parametrize("picked", ["count_alerts", "list_open_incidents"])
def test_a_status_question_is_never_answered_from_alerts_or_incidents(picked):
    analytics = Health()
    box = api.chat_box(ScriptedModel(tool(picked)), analytics, identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    out = box.answer(api.ChatIn(message="في حاجة حرجة في الأجهزة؟"))
    assert analytics.asked and "[S1]" in out["answer"]
    assert not [c for c in analytics.calls if "alert" in c[0] or "incident" in c[0]]


def test_a_named_asset_is_passed_on_from_the_users_words():
    analytics = Health()
    box = api.chat_box(ScriptedModel("?"), analytics, identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    out = box.answer(api.ChatIn(message="وضع CRAC Unit 1 إيه؟"))
    assert "1 " in out["answer"] and "CRAC Unit 1" in out["answer"] and "Air Handler 1" not in out["answer"]


def test_a_limited_account_cannot_tell_a_hidden_name_from_a_wrong_one():
    who, answers_seen = user("equipment.view", scopes=(Scope(1, "CCTV"),)), []
    for name in ("CRAC Unit 1", "Pump 999"):               # the first exists, outside this account's system
        analytics = Health(items=[i for i in ITEMS if i["system"] == "CCTV"])
        analytics.reads["name_lexicon"] = [i["name"] for i in ITEMS]
        out = api.chat_box(ScriptedModel("Which asset?"), analytics, identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                           db_errors=(DbUnavailable,), mode="conversation").answer(api.ChatIn(message=f"حالة {name} ايه؟"), authorization=who)
        answers_seen.append(out["answer"])
    assert answers_seen[0] == answers_seen[1]


@pytest.mark.parametrize("who", [user(), user("alerts.view"), user("equipment.view", scopes=(Scope(1, "CCTV"),)),
                                 user(scopes=(Scope(1, "CCTV"),))])
@pytest.mark.parametrize("message,prior", [("حالة {}؟", None), ("What state is {} in?", None), ("طمني على {}", None),
                                           ("What is the temperature in {}?", None), ("درجة الحرارة في {} كام؟", None),
                                           ("is that normal?", "What is the temperature in {}?")])
@pytest.mark.parametrize("draft", ["Which one do you mean?", "I will check that for you.", "Do you mean {}?"])
def test_no_wording_tells_an_account_without_the_data_whether_a_name_exists(who, message, prior, draft):
    seen = []
    for name in ("Secret Pump", "Ghost Pump"):               # only the first is stored
        analytics = Health(items=[asset("Secret Pump", "Vault", "HVAC", "OK", "No warning or critical events")])
        history = [{"role": "user", "content": prior.format(name)}] if prior else []
        box = api.chat_box(ScriptedModel(*[draft.format(name)] * 3), analytics, identity=FakeIdentity(codes=("HQ",)),
                           use_llm_default=True, db_errors=(DbUnavailable,), mode="conversation")
        out = box.answer(api.ChatIn(message=message.format(name), history=history), authorization=who)
        seen.append((out["answer"].replace(name, "X"), out["grounding"].get("mode"), len(analytics.asked)))
    assert seen[0] == seen[1]


@pytest.mark.parametrize("who", [user(), user("alerts.view"), user("equipment.view", scopes=(Scope(1, "CCTV"),))])
@pytest.mark.parametrize("message,prior", [("Tell me about CRAC Unit 1", None), ("and is it fine?", "Tell me about CRAC Unit 1")])
def test_a_limited_account_is_still_never_told_the_state_of_an_asset_without_a_read(who, message, prior):
    claim = "CRAC Unit 1 is working normally."
    history = [{"role": "user", "content": prior}] if prior else []
    box = api.chat_box(ScriptedModel(claim, claim, claim), Health(), identity=FakeIdentity(codes=("HQ",)), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    out = box.answer(api.ChatIn(message=message, history=history), authorization=who)
    assert "working normally" not in out["answer"]


def test_a_system_with_no_assets_is_not_described_as_an_unmatched_name():
    out, _ = ask("Any problems with the fire alarm?", system="FIRE_ALARM")
    assert "no equipment matching" in out["answer"] and "that name" not in out["answer"]


@pytest.mark.parametrize("hidden", [1, 2, 11])
def test_the_arabic_count_of_unlisted_assets_reads_for_any_number(hidden):
    items = [asset(f"Pump {i}", "Plant", "HVAC", "CRITICAL", "1 active critical condition(s)")
             for i in range(equipment_status.MAX_LISTED + hidden)]
    out, _ = ask("اعرض حالة الأجهزة", analytics=Health(items=items))
    assert f"أجهزة أخرى غير مذكورة هنا: {hidden}. صفحة الأجهزة تعرضها كلها." in out["answer"]


@pytest.mark.parametrize("lang,words", [("en", "equipment status"), ("ar", "حالة الأجهزة")])
@pytest.mark.parametrize("texts", ["NOT_AVAILABLE", "RESTRICTED_SAFE"])
def test_a_limited_reply_offers_equipment_status_only_to_an_account_that_has_it(lang, words, texts):
    said = getattr(conversation, texts)
    for permissions, offered in ((("equipment.view", "analytics.run"), True), (("analytics.run",), False)):
        who = user(*permissions, scopes=(Scope(1, "HVAC"),))
        ctx = tool_outcomes.TurnContext(text="", lang=lang, body=None, analytics=None, authorization=who, identity=None)
        reply = conversation._safe_text(ctx, said, None)
        assert (words in reply) is offered and (reply == said[lang]) is not offered
