"""Internal instructions (retry and routing notices, tool wording) never reach the user. Regression: "قولي نكتة" drew a
garbled draft, the draft triggered the building-data notice, and the model's apology TO THE NOTICE was sent to the user."""
import pytest

from app.boxes.chat import api
from app.boxes.chat.impl import conversation, greetings, verifier
from app.boxes.db.api import DbUnavailable
from tests.fakes.analytics import FakeAnalytics
from tests.fakes.identity import FakeIdentity
from tests.fakes.scripted_model import ScriptedModel

APOLOGY = "عفواً، لم أكن أقصد أن أذكر بيانات المبنى دون استخدام أداة. هل تريد أن أشارك نكتة أخرى؟"
LEAKS = [APOLOGY, "آسف، من غير ما استخدم أداة مقدرش أقول. تحب حاجة تانية؟", "تم استلام إشعار النظام، هحاول تاني.",
         "Sorry, I stated data without using a tool. Anything else?", "My previous reply was rejected, so here is another one.",
         "Understood the system notice. How can I help?", "I will not use a tool call here.", "NUM_NOT_IN_FACTS: fixed."]


@pytest.fixture(autouse=True)
def fresh():
    conversation._lexicon_cache.clear()


def talk(model, message):
    box = api.chat_box(model, FakeAnalytics(chat_reads={}), identity=FakeIdentity(), use_llm_default=True,
                       db_errors=(DbUnavailable,), mode="conversation")
    return box.answer(api.ChatIn(message=message))


@pytest.mark.parametrize("leak", LEAKS)
def test_a_reply_about_the_platform_machinery_is_never_sent(leak):
    out = talk(ScriptedModel(leak), "احكيلي حاجة حلوة عن القطط")
    assert leak not in out["answer"] and out["answer"] and not verifier._META.search(out["answer"])


def test_the_reply_to_the_routing_notice_is_thrown_away():
    """Draft with a claim -> routing notice -> the model answers the notice -> that text is not used."""
    model = ScriptedModel("There are 7 open alerts right now.", APOLOGY, "I can look that up if you like. What would you like to check?")
    out = talk(model, "tell me something")
    assert "أداة" not in out["answer"] and "7" not in out["answer"]
    assert "System notice" not in out["answer"] and len(model.calls) >= 3      # the notice was sent, its answer was not used


@pytest.mark.parametrize("bad", ["نكتة عن القطط السلم电梯就停在这里吧，下面我会按照指示继续。", "Sure, here is one about cats."])
def test_a_language_failure_is_rewritten_without_a_data_notice(bad):
    model = ScriptedModel(bad, "القط قال للفار: تعالى نلعب. الفار قال: لأ، اللعبة دي عارفها.")
    out = talk(model, "احكيلي حاجة حلوة عن القطط")
    assert out["answer"].startswith("القط قال")
    assert len(model.calls) == 2 and "System notice" not in str(model.calls[1]["messages"])
    assert model.calls[1]["messages"][-1]["role"] == "system" and bad not in str(model.calls[1]["messages"])


def test_an_ordinary_question_about_tools_is_not_mistaken_for_a_leak():
    for text in ("A torque wrench is a common maintenance tool.", "المفك أداة بسيطة للصيانة.", "BMS is a building system."):
        assert verifier.META_REFERENCE not in verifier.verify(text, facts=[], sources=[], has_tool_result=False, user_text="x",
                                                              language="ar" if "أداة" in text else "en")


@pytest.mark.parametrize("message,words", [("منور", "ده نورك"), ("يا صباح الورد", "صباح النور"), ("تصبح على خير", "من أهله"),
                                           ("يلا سلام", "مع السلامة"), ("مع السلامة يا باشا", "مع السلامة"), ("تسلم ايدك", "العفو"),
                                           ("تمام شكرا", "العفو"), ("السلام عليكم", "وعليكم السلام"), ("تمام الحمد لله", "الحمد لله"),
                                           ("قولي نكتة", "تكييف"), ("انت مين؟", "Anzma AI Insight")])
def test_small_talk_gets_the_matching_reply_without_the_model(message, words):
    model = ScriptedModel("unused")
    assert words in talk(model, message)["answer"] and not model.calls


@pytest.mark.parametrize("message", ["شكرا، كام تنبيه مفتوح؟", "سلام، هو فيه حوادث؟", "تمام وريني الكاميرات",
                                     "ممكن تساعدني في درجة حرارة السيرفر", "انت مين اللي فتح الباب"])
def test_small_talk_with_a_question_is_not_swallowed(message):
    assert greetings.egyptian(message) is None


def test_every_fixed_reply_passes_the_verifier():
    for _, (phrases, reply) in greetings._KINDS.items():
        assert verifier.verify(reply, facts=[], sources=[], has_tool_result=False, user_text=phrases[0], language="ar") == []


@pytest.mark.parametrize("text", ["أقدر أساعد في حاجات كتير زي التحكم في الأجهزة.", "ممكن أشغل لك التكييف."])
def test_offering_to_control_equipment_is_refused(text):
    assert verifier.ACTION_CLAIM in verifier.verify(text, facts=[], sources=[], has_tool_result=False, user_text="x", language="ar")


@pytest.mark.parametrize("text", ["أنا للاطلاع بس، ومش بتحكم في أي جهاز.", "لا أستطيع التحكم في المعدات.", "BMS نظام بيتحكم في التكييف."])
def test_saying_it_is_read_only_or_explaining_a_bms_is_fine(text):
    assert verifier.ACTION_CLAIM not in verifier.verify(text, facts=[], sources=[], has_tool_result=False, user_text="x", language="ar")


def test_a_feminine_verb_is_refused():
    assert verifier.FEMININE_ADDRESS in verifier.verify("ولا شفتي حاجة حلوة؟", facts=[], sources=[], has_tool_result=False,
                                                       user_text="انا زهقان", language="ar")
