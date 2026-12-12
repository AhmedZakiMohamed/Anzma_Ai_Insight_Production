"""Prompts live in versioned files inside the Model box (step 10). Each must equal, byte for byte, the inline string it
replaced. The literals below were captured from the code before the move (explanation.SYSTEM_PROMPT and the tool-router
prompt in chat_lite._operational_query at 7ec6bd6); do not edit them: a new wording is a new file (<name>.v2.txt)."""
import hashlib

from app.boxes.model.api import load_prompt

ALERT_EXPLANATION_V1 = (
    'You are an assistant for a building operations team. You receive ONE alert as JSON evidence.\nRules:\n1. Use only facts, numbers and times that appear in the evidence. Do not calculate new numbers, do not estimate, and do not mention devices or causes that are not in the evidence.\n2. The summary MUST cite events using ONLY refs from the evidence (e.g. [E1], [E2]). Every statement about a reading needs a citation.\nSquare brackets are reserved for event refs such as [E2]. Refer to causes and actions in plain words, never with brackets or codes like [C1].\n3. Choose cause_ids and action_ids only from allowed_causes and allowed_actions. Do not write new causes or actions.\n4. Times are UTC in HH:MM form. Write times exactly as they appear in the evidence.\n5. If the evidence is not enough to name a cause, say so in the summary and return an empty cause_ids list.\nReturn JSON only: {"summary": "2-3 sentences with citations", "cause_ids": [], "action_ids": [], "evidence_refs": [], "confidence": "low|medium|high"}'
)
CHAT_TOOL_ROUTER_V1 = (
    "Select exactly one supplied operational analytics tool for the user's request. Only use dates explicitly stated as YYYY-MM-DD; do not guess missing dates. Use only the supplied arguments that are directly supported by the request. Do not write SQL, calculate values, or call any other capability."
)
# G-60 (step 16): the two inline user-message texts of explanation.py at c6b4f9b
REMINDER_V1 = ("Cite events only as [E<number>] with refs that exist in evidence.events, one ref per bracket. "
               "Never put causes, actions or ids such as FAN_FAILURE or C1 in brackets; name them in plain words. "
               "Use only numbers and times that appear in evidence.")
SHA256 = {"alert_explanation": "fe88e38e968ce867c4eefceac52773c30be7ca15bc4cf1ed7d06a879a22dcb67",
          "chat_tool_router": "c7076ed61734cbdc114b2585a93ff291614d1558ab0072ed6b70d1c6db01b0b5"}


def test_prompt_files_equal_the_strings_they_replaced():
    for name, old in (("alert_explanation", ALERT_EXPLANATION_V1), ("chat_tool_router", CHAT_TOOL_ROUTER_V1)):
        text = load_prompt(name, 1)
        assert text == old and hashlib.sha256(text.encode("utf-8")).hexdigest() == SHA256[name], name


def test_callers_send_the_file_text():
    from app.boxes.chat.impl import answers
    from app.boxes.alerts.impl import explanation
    assert explanation.SYSTEM_PROMPT == ALERT_EXPLANATION_V1
    assert answers.TOOL_ROUTER_PROMPT == CHAT_TOOL_ROUTER_V1


def test_explanation_user_texts_equal_the_inline_strings_they_replaced():   # G-60
    from app.boxes.alerts.impl import explanation
    assert explanation.REMINDER == REMINDER_V1
    violations = ["unknown ref E9", "number 41 not in evidence {violations}"]
    old = ("Your answer was rejected: " + "; ".join(violations)
           + ". Rewrite it using only numbers, times and citations present in the evidence.")
    assert explanation.RETRY.replace("{violations}", "; ".join(violations)) == old
