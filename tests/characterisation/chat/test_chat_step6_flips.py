"""Behaviour that step 6 (R3-5) removes: the chat_facts fixed answers inside POST /chat, and POST /ask.

Every test here records TODAY's behaviour and is expected to flip in step 6: chat_facts questions will then fall
through to the typed-tool / fallback paths, and /ask will return 404. Step 6 updates these goldens on purpose.
This module has its own fresh database (chat_env is module-scoped): /ask runs detection, which writes alerts and
incidents, and must not leak into the /chat goldens.
"""
import pytest

from chat_support import check_golden

# flips in step 6 (R3-5): every question below is answered by chat_facts.try_answer today
CHAT_FACTS = {
    "facts_building_status": {"message": "What is the current building status?", "hours": 24, "use_llm": False},
    "facts_recent_faults": {"message": "What were the recent faults?", "hours": 24, "use_llm": False},
    "facts_cctv_availability": {"message": "What is the CCTV availability percentage?", "hours": 24, "use_llm": False},
    "facts_network_issues": {"message": "Are there any network issues?", "hours": 24, "use_llm": False},
    "facts_repair_priorities": {"message": "What are the repair priorities?", "hours": 24, "use_llm": False},
    "facts_energy": {"message": "How did energy consumption change?", "hours": 24, "use_llm": False},
    "facts_critical_alerts": {"message": "How many critical alerts are in the selected window?", "hours": 24, "use_llm": False},
    "facts_hvac_system": {"message": "How is the HVAC doing?", "hours": 24, "use_llm": False},
    "facts_status_arabic": {"message": "ما حالة المبنى؟", "hours": 24, "use_llm": False},
    "facts_status_no_hours": {"message": "What is the current building status?", "use_llm": True},
}


@pytest.mark.parametrize("name", sorted(CHAT_FACTS))
def test_chat_facts_answer(chat_env, fake_model, name):  # flips in step 6 (R3-5)
    check_golden(name, chat_env.post("/chat", CHAT_FACTS[name]), model_calls=len(fake_model.calls))


# flips in step 6 (R3-5): /ask is removed and must return 404. Order matters (detection writes alerts), so one test.
ASK = [
    ("ask_unauthenticated", None, {"question": "Why is the CRAC temperature high?"}),
    ("ask_no_chat_permission", "no_chat", {"question": "Why is the CRAC temperature high?"}),
    ("ask_unsupported_domain", "admin", {"question": "Which doors were opened after hours?"}),
    ("ask_hvac_llm_off", "admin", {"question": "Why is the CRAC temperature high?", "use_llm": False}),
    ("ask_hvac_llm_on_fake", "admin", {"question": "Why is the CRAC temperature high?", "use_llm": True}),
    ("ask_restricted_doors_user", "doors_main", {"question": "Why is the CRAC temperature high?"}),
]


def test_ask_sequence(chat_env, fake_model):  # flips in step 6 (R3-5)
    for name, user, body in ASK:
        fake_model.calls.clear()
        check_golden(name, chat_env.post("/ask", body, user=user), model_calls=len(fake_model.calls))
