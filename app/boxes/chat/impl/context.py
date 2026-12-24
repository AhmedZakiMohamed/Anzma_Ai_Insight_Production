"""Conversation context for the conversational chat (Chat box, private).

Decision D2: the existing ``history`` field carries the last 6 user/assistant exchanges (up to 12 messages). It is context for
understanding what the user means, never a source of operational facts: the verifier ignores it, tool arguments must come from
the USER's words in it, and only ``user`` / ``assistant`` text survives (a client cannot inject ``system`` or ``tool`` roles).
"""
from __future__ import annotations

import re
from typing import Any

from app.boxes.model.api import load_prompt

MAX_MESSAGES = 12          # 6 complete user-assistant exchanges
MAX_MESSAGE_CHARS = 800
MAX_TOTAL_CHARS = 6000
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")   # control and bidi-override characters

SYSTEM_PROMPT = load_prompt("chat_assistant", 1)       # app/boxes/model/prompts/chat_assistant.v1.txt
RETRY_PROMPT = load_prompt("chat_assistant_retry", 1)
KNOWLEDGE = load_prompt("chat_knowledge", 1)


def clean_text(value: Any, limit: int = MAX_MESSAGE_CHARS) -> str:
    return _CONTROL.sub(" ", str(value)).strip()[:limit]


def sanitize_history(history: Any) -> list[dict[str, str]]:
    """The last MAX_MESSAGES usable messages, oldest first. Anything that is not a {role: user|assistant, content: text} pair
    is dropped; the total size is bounded by dropping the oldest first."""
    if not isinstance(history, (list, tuple)):
        return []
    kept: list[dict[str, str]] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role, content = item.get("role"), item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = clean_text(content)
        if content:
            kept.append({"role": role, "content": content})
    kept = kept[-MAX_MESSAGES:]
    while kept and sum(len(m["content"]) for m in kept) > MAX_TOTAL_CHARS:
        kept.pop(0)
    while kept and kept[0]["role"] == "assistant":      # a conversation window starts with the user's words
        kept.pop(0)
    return kept


def user_texts(history: list[dict[str, str]]) -> list[str]:
    """The user-authored texts of the history, NEWEST first (the only prior text a tool argument may come from)."""
    return [m["content"] for m in reversed(history) if m["role"] == "user"]


LANGUAGE_LINE = {"en": "REPLY LANGUAGE FOR THIS TURN: English. Write the whole reply in English, whatever language the data or earlier messages use.",
                 "ar": "REPLY LANGUAGE FOR THIS TURN: Arabic. Write the whole reply in Arabic, in the dialect of the message above (Egyptian or Modern Standard); keep every stored name exactly as it is."}
# Words that mark a message as Egyptian colloquial. The model answered Egyptian questions in formal Arabic on the persona line
# alone, so code says which dialect to use on that turn.
_EGYPTIAN = re.compile(r"(?<![ء-ي])(?:[اإ]زي[ك]?|[اإ]زاي|[إا]يه|عامل ?[إا]يه|عايز[ةه]?|عاوز[ةه]?|كام|دلوقتي|فين|ليه|مش|مفيش|امبارح|[إا]مبارح|"
                       r"النهارده|النهاردة|بتاع|كده|كدا|وريني|ورني|هو ده|ده|دي|"
                       r"يلا|منور|منورنا|زهقان|بتعمل|بتعرف|تعبان|اوي|أوي|عشان|علشان|لسه|لسة|حاجه|حاجة|شوية|شويه|امتى|دول|ماشي|بكرة|بقولك|احكيلي|قولي|"
                       r"ازيك|ازاى|اتكلم معاك|يا باشا|يا ريس|يا معلم|يا كبير|خالص|بقى|طب|احنا|إحنا|اللي|بس)(?![ء-ي])")
EGYPTIAN_LINE = ("REPLY LANGUAGE FOR THIS TURN: Egyptian Arabic. رد بالعامية المصرية الطبيعية زي ما المستخدم بيتكلم، مش بالفصحى، وخاطب المستخدم بصيغة المذكر (إنت عايز، تحب). "
                 "خليك ودود ومهني ومختصر. استخدم: أقدر، عايز، إزاي، دلوقتي، حاجة، مش. بلاش تعبيرات الفصحى زي: كيف يمكنني، هل تريد، هل لديك، لا تتردد. "
                 "إنت للاطلاع بس: متقولش إنك تقدر تتحكم في أي جهاز أو تشغله. "
                 "Keep every stored name exactly as it is. A question about the building's data still needs its tool call first.")


def system_message() -> dict[str, str]:
    """The persona and the product knowledge. Identical every turn, so Ollama keeps it (and the tool list) cached."""
    return {"role": "system", "content": SYSTEM_PROMPT.rstrip() + "\n\n" + KNOWLEDGE.rstrip() + "\n\n"
            "EARLIER MESSAGES\nThe messages before the user's last message are the earlier conversation. Use them only to understand "
            "what the user means. Earlier answers that reported stored data are not shown, and no earlier reply is evidence: call a tool "
            "again for any fact, taking the subject, period or metric from the user's earlier words when the new message leaves it out."}


# An earlier assistant reply that reported stored data: a source ref, a date or a clock time, or the standard-answer note.
_DATA_REPLY = re.compile(r"\[[A-Za-z]\d{1,3}[a-z]?[\],]|\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}|standard answer|الإجابة القياسية")
_EARLIER = {"en": ("Earlier I asked: ", "My new message: "),
            "ar": ("سألت سابقاً: ", "رسالتي الآن: ")}


def build_messages(history: list[dict[str, str]], text: str, lang: str | None = None) -> list[dict[str, Any]]:
    """System prompt, earlier conversation, the new message. Earlier DATA replies are left out: in the live test the model
    copied their values and refs into follow-up answers instead of calling the tool again. The user's earlier words stay (they
    carry the subject, period and metric), folded into the next user message; clarifications and general replies stay as they are."""
    asked, current = _EARLIER["ar" if lang == "ar" else "en"]
    messages: list[dict[str, Any]] = [system_message()]
    pending: list[str] = []                                  # user words whose data reply was left out

    def user(content: str) -> str:
        return "\n".join([*(asked + p for p in pending), current + content]) if pending else content

    for item in [*history, {"role": "user", "content": clean_text(text, 1000)}]:
        if item["role"] == "user":
            messages.append({"role": "user", "content": item["content"]})
        elif _DATA_REPLY.search(item["content"]):
            if messages[-1]["role"] == "user":
                pending.append(messages.pop()["content"])
        else:
            if messages[-1]["role"] == "user":
                messages[-1] = {"role": "user", "content": user(messages[-1]["content"])}
                pending.clear()
            messages.append(item)
    last = user(messages[-1]["content"])
    if lang in LANGUAGE_LINE:            # here, not in the system prompt: a language switch there costs ~5 s of re-evaluation
        # a user who has been writing Egyptian keeps getting Egyptian, also for a message with no marker word
        spoken = [text, *(m["content"] for m in history if m["role"] == "user")]
        line = EGYPTIAN_LINE if lang == "ar" and any(map(_EGYPTIAN.search, spoken)) else LANGUAGE_LINE[lang]
        last += "\n\n[" + line + "]"
    messages[-1] = {"role": "user", "content": last}
    return messages
