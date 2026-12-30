"""The ticket tools of the chat (Chat box, private; docs/plans/specs/tickets/PLAN_STAGE2.md).

Who handles it, a ticket's status, what to do, and a pre-filled request form. Everything is read through the Tickets box's
read-only ``ticket_reads``, with the caller's own permission and scope, and code writes every reply. Titles, team texts and
reasons are free text written by people: they are quoted to the user on one line and never sent to the model (``WITHHELD``).
The tools take no arguments from the model: ticket number, system and form text come from the user's words. Nothing here
writes; a request exists only after the user submits the form."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.boxes.analytics.api import AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsDataUnavailable
from app.boxes.chat.impl import access, answers, context, equipment_status, freshness, lexicon, tool_router

TEAM, STATUS, ADVICE, REQUEST = "find_ticket_team", "get_ticket_status", "get_ticket_advice", "prepare_ticket_request"
MAX_LISTED = 10
WITHHELD = "The answer was found and code shows it to the user. Do not describe or guess it."
SPECS = {name: tool_router.ToolSpec(name, description, {}, scoped_ok=True) for name, description in {
    TEAM: "Who handles a problem (مين المسؤول / أي فريق): the team responsible for a system or kind of problem, and who is on duty. No arguments.",
    STATUS: "Tickets (تذاكر): owner, status and time left of the ticket the user named, or the user's own open tickets. No arguments.",
    ADVICE: "What to do about a ticket (أعمل إيه): the stored recommended actions and what solved similar tickets. No arguments.",
    REQUEST: "Prepare a new request ticket (افتح تذكرة): opens a pre-filled form that the user checks and submits. It creates nothing. No arguments.",
}.items()}
DENIED = {"en": "Tickets are not available for your account.", "ar": "التذاكر غير متاحة لحسابك."}

_STATUS = {"new": ("New", "جديدة"), "in_progress": ("In progress", "قيد التنفيذ"), "waiting": ("Waiting for check", "بانتظار التأكيد"), "resolved": ("Resolved", "تم الحل")}
_PRIORITY = {"urgent": ("Urgent", "عاجلة"), "normal": ("Normal", "عادية"), "low": ("Low", "منخفضة")}

# ---- the user's words, matched on norm() text
_TICKET = re.compile(r"\btickets?\b|(?<![ء-ي])(?:و|ب|ل)?(?:ال|لل)?(?:تذكره|تذاكر|تذكرتي|تذاكري|تيكت|تيكتات|تيكتاتي|تكت)(?![ء-ي])")
_NUMBER = re.compile(r"\bt-(\d{4,12})\b|(?:\bticket|تذكره|تيكت|تكت)\s*(?:number|no\.?|رقم)?\s*#?\s*(?:t-)?(\d{1,12})\b")
_MINE = re.compile(r"\bmy (?:\w+ ){0,2}tickets?\b|\btickets? (?:are |is )?(?:assigned to me|do i have|i have)\b|\bopen tickets\b|\b(?:show|list)\b.*\btickets\b"
                   r"|تذاكري|تيكتاتي|تذكرتي|(?:تذاكر|تيكتات|تذكره|تيكت) (?:ال\S+ )?(?:بتاعتي|بتاعي|عندي|عليا|علي|الخاصه بي|المسنده (?:الي|لي))(?![ء-ي])"
                   r"|عندي (?:كام |كم |اي )?(?:تذكره|تذاكر|تيكت)|(?:تذاكر|تيكتات) المفتوحه")
_CHANGE = re.compile(r"\b(?:assign|reassign|move|transfer|delete|cancel|close|reopen|resolve|comment|reply)\b"
                     r"|(?<![ء-ي])(?:اسند|حول|اقفل|قفل|الغ|الغي|احذف|انقل)(?![ء-ي])")
_ADVICE = re.compile(r"\bwhat (?:should|must|do) (?:i|we) do\b|\bwhat to do\b|\bhow (?:do|can|should|to)(?: i| we)? (?:fix|solve|resolve|handle)\b"
                     r"|\bwhat(?:'s| is) the (?:fix|solution|next step)\b"
                     r"|(?<![ء-ي])(?:(?:اعمل|نعمل) (?:ايه|اي)|ماذا (?:افعل|نفعل)|(?:احل|اصلح|نحل|نصلح)\S* ازاي|(?:ازاي|كيف) (?:احل|اصلح|نحل|نصلح|اتعامل)\S*"
                     r"|ما الحل|ايه الحل|اتصرف ازاي)(?![ء-ي])")
_FILL = set("now next about it this that with for here so ok and then the alert to please دلوقتي الان طب طيب ده دي هنا التنبيه في فيه فيها مع هذا هذه".split())
_WHO = re.compile(r"\bwho(?:'s| is| are)? (?:handles?|handling|responsible|in charge|on duty|takes care|deals? with|fix(?:es)?|looks after)\b"
                  r"|\bwho (?:should|do|can) (?:i|we) (?:call|contact|ask|tell|talk to)\b|\b(?:which|what) team\b"
                  r"|(?<![ء-ي])(?:مين|من) (?:هو |هي )?(?:ال)?(?:مسوول\S*|مسيول\S*|مناوب\S*|ماسك\S*|بيتعامل|يتعامل|يتولي|بيصلح|اللي بيصلح|اللي ماسك)(?![ء-ي])"
                  r"|(?<![ء-ي])(?:اي|انهي|ما هو) (?:ال)?(?:فريق|تيم)(?![ء-ي])|(?<![ء-ي])(?:اكلم|اتصل ب|ابلغ) مين(?![ء-ي])")
_THIS = re.compile(r"\b(?:this|that|it)\b|(?<![ء-ي])(?:ده|دي|دا|هذا|هذه|عنه|عنها)(?![ء-ي])")
_LOW = re.compile(r"\bnot urgent\b|\blow priority\b|مش مستعجل|غير عاجل|مش عاجل|مش ضروري")
_URGENT = re.compile(r"\burgent(?:ly)?\b|\basap\b|\bemergency\b|عاجل|ضروري|مستعجل|طاري")
# words of a "who handles ..." question that say nothing about the problem
_PLAIN = set("which what team teams handle handles handling responsible charge duty takes care deals with fixes looks after should call contact "
             "tell talk this that there building problem problems issue issues please about from their have the "
             "المسوول مسوول المسيول مسيول فريق الفريق اللي المبني مشكله المشكله بيصلح بيتعامل يتعامل يتولي ماسك المناوب مناوب اكلم ابلغ اتصل".split())


def _id(state: Any, key: str) -> int | None:
    """An id of the conversation context. The client sends it back, so it only selects a record; scope is checked on the read."""
    value = state.get(key) if isinstance(state, dict) else None
    return value if type(value) is int and 0 < value < 2**62 else None


def _number(said: str) -> int | None:
    found = _NUMBER.search(said)
    return int(found[1] or found[2]) or None if found else None


def _said(text: str) -> str:
    return " ".join(lexicon.norm(text).split())


def intent(text: str, state: Any) -> str | None:
    """The tool a message clearly asks for, from its words and the conversation context; None leaves it to the normal routing."""
    said = _said(text)
    named = bool(_number(said) or _TICKET.search(said))
    if advice := _ADVICE.search(said):
        rest = re.sub(r"[^\w\s]", " ", said[:advice.start()] + " " + said[advice.end():])
        in_context = _id(state, "last_ticket_id") or _id(state, "last_alert_id")
        if named or (in_context and set(rest.split()) <= _FILL):
            return ADVICE
    if lexicon.TICKET_REQUEST.search(said):
        return REQUEST
    if named and _CHANGE.search(said):
        return None                                  # assigning, closing and the like are not done from the chat
    if _number(said):
        return STATUS
    if _MINE.search(said) or (named and _THIS.search(said) and _id(state, "last_ticket_id")):
        return STATUS
    return TEAM if _WHO.search(said) else None


# ------------------------------------------------------------------------------------------------------------- wording
def _pick(pair: tuple[str, str], lang: str) -> str:
    return pair[lang == "ar"]


def _plain(text: Any, limit: int = 300) -> str:
    """Free text written by people, as one line, so it cannot pass for lines of the reply."""
    line = " ".join(context.clean_text(text, limit + 1).split())
    return line if len(line) <= limit else line[:limit] + "…"


def _reply(text: str, lang: str, sources: list, sufficient: bool = True, **extra: Any) -> dict:
    return equipment_status._reply(text, lang, sources, sufficient, **extra)


def _source(ref: str, ticket: dict) -> dict:
    return {"ref": ref, "text": f"Ticket {ticket['number']}, read {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"}


def _left(ticket: dict, lang: str) -> str:
    minutes = round((freshness.parse(ticket["due_at"]) - datetime.now(timezone.utc)).total_seconds() / 60)
    days, hours, rest = abs(minutes) // 1440, abs(minutes) // 60 % 24, abs(minutes) % 60
    units = ("d", "h", "min") if lang == "en" else ("يوم", "ساعة", "دقيقة")
    span = " ".join(f"{n} {unit}" for n, unit in zip((days, hours, rest), units) if n) or f"0 {units[2]}"
    if minutes < 0:
        return f"late by {span}" if lang == "en" else f"متأخرة {span}"
    return f"{span} left" if lang == "en" else f"متبقٍ {span}"


def _one(ticket: dict, lang: str) -> dict:
    en = lang == "en"
    where = [ticket["building_code"], ticket["system_type_code"] and equipment_status._system(ticket["system_type_code"], lang),
             ticket["equipment"] and _plain(ticket["equipment"], 200)]
    lines = [f"{'Ticket' if en else 'التذكرة'} {ticket['number']} [T1]: \"{_plain(ticket['title'], 200)}\"",
             f"{'Status' if en else 'الحالة'}: {_pick(_STATUS[ticket['status']], lang)}",
             f"{'Team' if en else 'الفريق'}: {_plain(ticket['team_name'])}",
             f"{'Owner' if en else 'المسؤول'}: {_plain(ticket['owner']) if ticket['owner'] else 'nobody yet' if en else 'لا أحد بعد'}",
             f"{'Priority' if en else 'الأولوية'}: {_pick(_PRIORITY[ticket['priority']], lang)}",
             f"{'Where' if en else 'المكان'}: {', '.join(w for w in where if w)}"]
    if ticket["status"] == "resolved":
        lines.append(f"{'Resolved at' if en else 'وقت الحل'}: {equipment_status._time(ticket['resolved_at'])}")
    else:
        lines.append(f"{'Due' if en else 'الموعد'}: {equipment_status._time(ticket['due_at'])} ({_left(ticket, lang)})")
    return _reply("\n".join(lines), lang, [_source("T1", ticket)], session_state={"last_ticket_id": ticket["id"]})


def _mine(tickets: list[dict], lang: str, ask: str = "") -> dict:
    en = lang == "en"
    if not tickets:
        text = "You have no open tickets as owner or helper [T1]." if en else "لا توجد تذاكر مفتوحة أنت مسؤول عنها أو تساعد فيها [T1]."
        return _reply("\n".join(filter(None, [text, ask])), lang, [{"ref": "T1", "text": "Your open tickets"}], count=0)
    shown = tickets[:MAX_LISTED]
    lines = [(f"Your open tickets, as owner or helper: {len(tickets)}." if en else f"تذاكرك المفتوحة (مسؤول أو مساعد): {len(tickets)}.")]
    lines += [f"- [T{i}] {t['number']} \"{_plain(t['title'], 120)}\": {_pick(_STATUS[t['status']], lang)}, "
              f"{'due' if en else 'الموعد'} {equipment_status._time(t['due_at'])} ({_left(t, lang)})" for i, t in enumerate(shown, 1)]
    if len(tickets) > len(shown):
        lines.append("The My tickets page shows all of them." if en else "صفحة تذاكري تعرضها كلها.")
    return _reply("\n".join(filter(None, [*lines, ask])), lang, [_source(f"T{i}", t) for i, t in enumerate(shown, 1)], count=len(tickets))


def _not_found(lang: str) -> dict:
    return _reply("I found no ticket with that number among the tickets you can see." if lang == "en"
                  else "لم أجد تذكرة بهذا الرقم ضمن التذاكر المتاحة لك.", lang, [], sufficient=False)


# --------------------------------------------------------------------------------------------------------------- tools
def _teams(said: str, lang: str, building: str | None, tickets: Any, allowed: Any) -> dict:
    en = lang == "en"
    system = equipment_status.named_system(said).get("system")
    teams = tickets.who_handles(allowed, building_code=building, system=system)
    if not teams:
        return _reply("I found no team for that in the buildings and systems you can see." if en
                      else "لم أجد فريقاً لذلك ضمن المباني والأنظمة المتاحة لك.", lang, [], sufficient=False)
    head = "Teams for" if en else "الفرق المختصة بـ"
    about = equipment_status._system(system, lang) if system else ("what you can see" if en else "ما يمكنك الاطلاع عليه")
    if system is None:                               # no system named: the problem may be in a team's own "helps with" text
        words = {w for w in re.findall(r"\w{4,}", said)} - _PLAIN
        if words and (named := [t for t in teams if any(w in _said(f"{t['name']} {t['helps_with']}") for w in words)]):
            teams, about = named, ("the words in your question" if en else "الكلمات الواردة في سؤالك")
    lines, sources = [f"{head} {about}:"], []
    for i, team in enumerate(teams[:MAX_LISTED], 1):
        name, helps = _plain(team["name"], 100), _plain(team["helps_with"], 500)
        duty = _plain(team["on_duty"], 100) if team["on_duty"] else ("nobody is set" if en else "لم يُحدَّد أحد")
        note = "" if team["by_rule"] else (" (default team: gets what no rule covers)" if en else " (الفريق الافتراضي: يستلم ما لا تغطيه قاعدة)")
        lines.append(f"- [T{i}] {name}{note}{'. Helps with: ' if helps and en else '. يساعد في: ' if helps else ''}{helps}. "
                     f"{'On duty' if en else 'المناوب الآن'}: {duty}")
        sources.append({"ref": f"T{i}", "text": "Ticket team rules"})
    if len(teams) > MAX_LISTED:
        lines.append(f"{len(teams) - MAX_LISTED} more teams are not listed; name the system." if en
                     else f"فرق أخرى غير مذكورة: {len(teams) - MAX_LISTED}. اذكر النظام.")
    return _reply("\n".join(lines), lang, sources)


def _advise(advice: dict, lang: str, incident: Any) -> dict:
    en, ticket = lang == "en", advice["ticket"]
    actions = incident(advice["incident_id"])["recommended_actions"] if incident and advice["incident_id"] else []
    lines = [f"{'Ticket' if en else 'التذكرة'} {ticket['number']} [T1]: \"{_plain(ticket['title'], 200)}\""]
    sources = [_source("T1", ticket)]
    if actions:
        lines.append("Recommended actions stored for its alerts (playbook):" if en else "الإجراءات الموصى بها المخزنة لتنبيهاتها (playbook):")
        lines += [f"- {_plain(a['text'], 500)}" for a in actions]
    else:
        lines.append("No stored recommended actions for this ticket." if en else "لا توجد إجراءات موصى بها مخزنة لهذه التذكرة.")
    if advice["similar"]:
        lines.append("What people wrote when they resolved tickets of the same equipment:" if en else "ما كُتب عند حل تذاكر سابقة لنفس الجهاز:")
        for i, old in enumerate(advice["similar"], 2):
            label = (("approved solution" if en else "حل معتمد") if old["approved"]
                     else "not reviewed" if en else "لم تتم مراجعته")
            lines.append(f"- [T{i}] {old['number']} ({equipment_status._time(old['resolved_at'])}, {label}): \"{_plain(old['reason'])}\"")
            sources.append(_source(f"T{i}", old))
    else:
        lines.append("No similar resolved tickets that you can see." if en else "لا توجد تذاكر مشابهة محلولة متاحة لك.")
    return _reply("\n".join(lines), lang, sources, sufficient=bool(actions or advice["similar"]), session_state={"last_ticket_id": ticket["id"]})


def _title(text: str) -> str:
    """The user's own words without "open a ticket for"."""
    words, found = text.split(), lexicon.TICKET_REQUEST.search(_said(text))
    if found:
        said = _said(text)
        before, after = words[:len(said[:found.start()].split())], words[len(said[:found.end()].split()):]
        words = after or before
    title = re.sub(r"^(?:for|about|to|that|because|on|regarding|عن|بخصوص|عشان|علشان|لان|ان)\s+", "", " ".join(words).strip(" :،,.-?؟"), flags=re.I)
    if found and not after:                          # "The AC leaks, please open a ticket"
        title = re.sub(r"(?:[\s,.;،]|\b(?:and|so|please|can you|could you|i want to|i need to)\b|(?<![ء-ي])(?:ممكن|لو سمحت|من فضلك|عايز|عاوز)(?![ء-ي]))+$",
                       "", title, flags=re.I)
    return title[:1].upper() + title[1:]


def _equipment(said: str, analytics: Any, authorization: Any, building: str | None) -> dict:
    """The one asset the user named, looked up in the equipment this account may see."""
    allowed = access.scoped(authorization, access.TOOL_PERMISSIONS[equipment_status.TOOL])
    if allowed is None:
        return {}
    try:
        items = analytics.equipment_health(equipment_status.DEFAULT_HOURS, building_code=building, authorization=allowed)["items"]
    except (AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsDataUnavailable):
        return {}                                    # the form still opens; the user fills this field
    return max((i for i in items if _said(i["name"]) in said), key=lambda i: len(i["name"]), default={})


def _draft(text: str, lang: str, building: str | None, tickets: Any, analytics: Any, authorization: Any, allowed: Any) -> dict:
    en, said = lang == "en", _said(text)
    asset = _equipment(said, analytics, authorization, building)
    title = _title(context.clean_text(text, 1000))
    choices = tickets.request_choices(allowed, building_code=building,
                                      system=equipment_status.named_system(text).get("system") or asset.get("system"))
    draft = {"title": title[:200], **choices, "equipment": asset.get("name"),
             "priority": "low" if _LOW.search(said) else "urgent" if _URGENT.search(said) else "normal",
             "notes": title if len(title) > 200 else ""}
    answer = ("I prepared a request form from your message [T1]. Nothing is created yet: open the form, check it, and press Create request."
              if en else "جهّزت نموذج طلب من رسالتك [T1]. لم يتم إنشاء أي شيء بعد: افتح النموذج وراجعه ثم اضغط Create request.")
    return _reply(answer, lang, [{"ref": "T1", "text": "Your message; nothing is saved"}], request_draft=draft)


def run(name: str, *, text: str, lang: str, building: str | None, state: Any, tickets: Any, incident: Any, analytics: Any,
        authorization: Any) -> dict | None:
    """The reply dict. None: advice on an alert that has no ticket the caller can see (the caller falls back to the alert's own
    suggestions). Raises ``access.AccessDenied`` and the DB box's errors. Tickets belong to people, so a caller without a user
    account (service token, authentication off) gets none, as on the ticket routes."""
    allowed = access.scoped(authorization, access.TOOL_PERMISSIONS[name]) if tickets is not None else None
    said = _said(text)
    number, known, alert = _number(said), _id(state, "last_ticket_id"), _id(state, "last_alert_id")
    if allowed is None:
        if name == ADVICE and alert and not number:
            return None
        raise access.AccessDenied(name)
    if name == REQUEST:
        return _draft(text, lang, building, tickets, analytics, authorization, allowed)
    if name == TEAM:
        if _THIS.search(said) and not equipment_status.named_system(said):
            ticket_id = known or (tickets.ticket_of_alert(alert, allowed) if alert else None)
            if ticket_id and (ticket := tickets.ticket(ticket_id, allowed)):
                return _one(ticket, lang)            # "who handles this?": the ticket names its team and owner
        return _teams(said, lang, building, tickets, allowed)
    if name == STATUS:
        ticket_id = number or (known if not _MINE.search(said) and _THIS.search(said) else None)
        if ticket_id is None:
            ask = "" if _MINE.search(said) else ("For another ticket, write its number, for example T-0004." if lang == "en"
                                                 else "لتذكرة أخرى اكتب رقمها، مثل T-0004.")
            return _mine(tickets.my_open(allowed), lang, ask)
        ticket = tickets.ticket(ticket_id, allowed)
        return _one(ticket, lang) if ticket else _not_found(lang)
    ticket_id = number or known
    if ticket_id is None and alert:
        ticket_id = tickets.ticket_of_alert(alert, allowed)
        if ticket_id is None:
            return None
    if ticket_id is None:
        return _mine(tickets.my_open(allowed), lang, "Which ticket do you mean? Write its number, for example T-0004." if lang == "en"
                     else "أي تذكرة تقصد؟ اكتب رقمها، مثل T-0004.")
    advice = tickets.advice(ticket_id, allowed, access.scoped(authorization, ("incidents.view",)))
    return _advise(advice, lang, incident) if advice else _not_found(lang)
