"""Behaviour that step 6 (R3-5) changed: the former chat_facts questions inside POST /chat, and the removed POST /ask.

The goldens were re-recorded in step 6: chat_facts questions now go through the remaining checked paths or get the
out-of-scope reply (chat_lite.OUT_OF_SCOPE); /ask is no longer a route (401 without credentials, 403 "no registered
permission policy" for a signed-in user: the auth middleware fails closed on unmapped paths before routing; 404 with
auth off, see tests/unit/test_chat_step6.py). This module has its own fresh database (chat_env is module-scoped).
"""
import pytest

from chat_support import check_golden
from test_chat_routes_characterisation import CASES

# re-recorded in step 6 (R3-5): every question below was answered by chat_facts.try_answer before step 6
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
def test_chat_facts_answer(chat_env, fake_model, name):  # re-recorded in step 6 (R3-5)
    check_golden(name, chat_env.post("/chat", CHAT_FACTS[name]), model_calls=len(fake_model.calls))


# re-recorded in step 6 (R3-5): /ask is removed
ASK = [
    ("ask_unauthenticated", None, {"question": "Why is the CRAC temperature high?"}),
    ("ask_no_chat_permission", "no_chat", {"question": "Why is the CRAC temperature high?"}),
    ("ask_unsupported_domain", "admin", {"question": "Which doors were opened after hours?"}),
    ("ask_hvac_llm_off", "admin", {"question": "Why is the CRAC temperature high?", "use_llm": False}),
    ("ask_hvac_llm_on_fake", "admin", {"question": "Why is the CRAC temperature high?", "use_llm": True}),
    ("ask_restricted_doors_user", "doors_main", {"question": "Why is the CRAC temperature high?"}),
]


def test_ask_sequence(chat_env, fake_model):  # re-recorded in step 6 (R3-5)
    for name, user, body in ASK:
        fake_model.calls.clear()
        check_golden(name, chat_env.post("/ask", body, user=user), model_calls=len(fake_model.calls))


def test_no_chat_request_writes_alerts_or_incidents(chat_env, fake_model):
    """Done-when of step 6: no chat request (every chat case recorded here, /ask included) adds or changes alerts
    or incidents. Before step 6, POST /ask ran detection and wrote both."""
    snapshot = ("SELECT (SELECT count(*) FROM alerts) AS alerts, (SELECT count(*) FROM incidents) AS incidents, "
                "(SELECT md5(coalesce(string_agg(alert_id || status || last_ts::text, ',' ORDER BY alert_id), '')) "
                "FROM alerts) AS alert_rows, "
                "(SELECT md5(coalesce(string_agg(incident_id || status || last_ts::text, ',' ORDER BY incident_id), '')) "
                "FROM incidents) AS incident_rows")
    before = chat_env.db.execute(snapshot).fetchone()
    for body in CHAT_FACTS.values():
        chat_env.post("/chat", body)
    for _, user, body in ASK:
        chat_env.post("/ask", body, user=user)
    for user, body, router in CASES.values():
        fake_model.router_replies.clear()
        fake_model.router_replies.update(router)
        chat_env.post("/chat", body, user=user)
    assert chat_env.db.execute(snapshot).fetchone() == before
