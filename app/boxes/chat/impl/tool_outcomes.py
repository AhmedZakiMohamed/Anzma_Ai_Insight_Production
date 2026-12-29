"""Tool execution for the conversational chat (Chat box, private).

The model asks for a tool; this module decides whether the call is allowed and meaningful, runs it through the SAME read
services and answer cores the router chat uses (no SQL, no new data access), and returns a ``ToolOutcome``: the fact package the
model writes from, plus the original template reply kept as the safe fallback.

Principle P3 of the spec: a tool argument must be something the USER said. The model may choose the tool, but a period, a
severity filter, an alert window, an asset or zone name is accepted only when it appears in the user's own text (the current
message, or earlier user messages of the history). Otherwise the outcome is ``needs_input`` and the model asks the user.
Restricted accounts keep exactly today's tool set (``scoped_ok``) and scope; see ``systems_for``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from app.boxes.chat.impl import access, answers, equipment_status, lexicon, ticket_tools, tool_router
from app.boxes.chat.impl.tool_router import REGISTRY, InvalidSelection, ToolNotPermitted, ToolSpec

log = logging.getLogger("anzma.chat")

SUGGEST_ACTIONS = "suggest_alert_actions"
_SUGGEST_SPEC = ToolSpec(SUGGEST_ACTIONS,
                         "Playbook-based suggested actions for the alert the user was just shown or asked about. Takes no arguments "
                         "(the alert is taken from the conversation context). Use when the user asks how to fix or handle it.",
                         {}, scoped_ok=False)
CONVERSATION_SPECS: dict[str, ToolSpec] = {**REGISTRY, SUGGEST_ACTIONS: _SUGGEST_SPEC, equipment_status.TOOL: equipment_status.SPEC,
                                          **ticket_tools.SPECS}
# conversation-only wording (the router mode's declarations are pinned and unchanged)
for _name, _description in {
    "count_alerts": "Alerts (تنبيهات / إنذارات): count or list stored alert records, optionally only open ones or one severity, "
                    "optionally in the last N hours. Use it for any question about alerts, including which one is critical.",
    "list_open_incidents": "Incidents (حوادث) only: list the currently open incidents. Never use it for alerts (تنبيهات).",
    "rank_offline_devices": REGISTRY["rank_offline_devices"].description + " The system argument is optional: without it "
                            "every system is ranked. Never ask the user which system.",
}.items():
    CONVERSATION_SPECS[_name] = replace(CONVERSATION_SPECS[_name], description=_description)
_INCIDENT_WORD = re.compile(r"incident|حادث|حوادث", re.I)
_ASKS_COUNT = re.compile(r"\bhow many\b|\bcount\b|\bnumber of\b|\btotal\b|(?<![ء-ي])[وف]?كا?م(?![ء-ي])|(?<![ء-ي])(?:و|ال)?عدد(?![ء-ي])", re.I)

PERIOD_OPTIONS = "a start and end date written as YYYY-MM-DD, or one of: today, yesterday, the last 7 days, the last 30 days, this month, last month"
_REPLY_KEYS = {"answer", "language", "source", "grounding", "sources", "data_sufficient", "window", "notes"}
MAX_FACT_ROWS = 20


@dataclass
class ToolOutcome:
    tool: str
    status: str                                  # ok | needs_input | denied | error
    summary: str = ""                            # the template text of the answer, as "verified_summary" for the model
    facts: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)
    limitations: list = field(default_factory=list)
    reply: dict | None = None                    # the router chat's own reply for this call: the fallback and the response base
    missing: list = field(default_factory=list)
    hint: str = ""

    lang: str = "en"
    judgement: bool = False

    def payload(self) -> dict:
        """What the model receives as the tool message (data, never instructions)."""
        body: dict[str, Any] = {"tool": self.tool, "status": self.status}
        if self.status == "needs_input":
            body.update(missing=self.missing, instruction="Ask the user for the missing information in their language. " + self.hint)
        elif self.status == "denied":
            body["instruction"] = ("This is not available for the user's account. Say so politely and offer what you can look up. "
                                   "Do not say whether the data exists.")
        elif self.status == "error":
            body["instruction"] = self.hint or "The tool call was not valid."
        else:
            body.update(verified_summary=self.summary, facts=self.facts, sources=self.sources, limitations=self.limitations)
            body["reply_rules"] = ("Reply in " + ("Arabic" if self.lang == "ar" else "English") + ". Cite with "
                                   + (", ".join(f"[{s.get('ref')}]" for s in self.sources[:8]) or "no refs")
                                   + " only. Write dates exactly as given; the data may not be from today, so never write "
                                   + ("اليوم or أمس." if self.lang == "ar" else "today or yesterday."))
            if self.judgement:
                body["reply_rules"] += (" The user asks whether this is normal. No threshold is in this result: give the value "
                                        "and say you cannot tell whether it is normal. Name no range or limit.")
        return body


@dataclass
class TurnContext:
    text: str
    lang: str
    body: Any
    analytics: Any
    authorization: Any
    identity: Any
    user_prior: list = field(default_factory=list)      # earlier USER messages of the history, newest first
    session_state: dict = field(default_factory=dict)
    tickets: Any = None                                 # the Tickets box's read-only reads; None = ticket tools off
    incident: Any = None                                # incident id -> the stored incident
    names: list = field(default_factory=list)           # stored asset and zone names (for recognising, never for showing)

    @property
    def restricted(self) -> bool:
        return self.authorization is not None and not self.authorization.is_unrestricted

    @property
    def all_user_text(self) -> str:
        return " \n".join([self.text, *self.user_prior])


def tools_for(authorization: Any) -> list[dict]:
    """The tool declarations this caller is offered: a restricted caller sees only the ``scoped_ok`` tools."""
    restricted = authorization is not None and not authorization.is_unrestricted
    return [spec.declaration() for name, spec in CONVERSATION_SPECS.items()
            if (spec.scoped_ok or not restricted) and may_use(authorization, name)]


def may_use(authorization: Any, tool: str) -> bool:
    """The caller holds the platform permissions behind this tool (scoped tools: for some scope; others: for everything)."""
    needed = access.TOOL_PERMISSIONS[tool]
    if CONVERSATION_SPECS[tool].scoped_ok:
        return authorization is None or access.scoped(authorization, needed) is not None
    return access.may_read_all(authorization, needed)


def systems_for(authorization: Any, door: bool, system: str | None = None) -> list[str] | None:
    """The systems an analytics tool may read for this caller. None = no restriction (an unrestricted caller). A restricted
    caller gets the tool's eligible systems intersected with the systems of its role (all of them when the role is
    building-only); the Analytics box then checks every building/system pair against the Authorization again."""
    eligible = {"ACCESS_CONTROL"} if door else {"NETWORKING", "CCTV"}
    if authorization is None or authorization.is_unrestricted:
        return [system] if system else None
    allowed = eligible if authorization.has_all_systems else eligible & set(authorization.system_codes)
    if system:
        allowed = allowed & {system}
    return sorted(allowed)


# ------------------------------------------------------------------------------------------------------ outcomes
def _needs(tool: str, missing: str, hint: str) -> ToolOutcome:
    return ToolOutcome(tool, "needs_input", missing=[missing], hint=hint)


def _error(tool: str, hint: str) -> ToolOutcome:
    return ToolOutcome(tool, "error", hint=hint)


def _denied(tool: str) -> ToolOutcome:
    return ToolOutcome(tool, "denied")


def _compact_result(result: dict) -> dict:
    """The analytics envelope reduced to what the model needs: totals, status, limits and the first rows (scalars only)."""
    rows = []
    for row in (result.get("rows") or [])[:MAX_FACT_ROWS]:
        rows.append({k: v for k, v in row.items() if k != "evidence_refs" and isinstance(v, (str, int, float, bool)) and v is not None})
    return {"analysis": result.get("tool"), "status": result.get("status"), "complete": result.get("complete"),
            "total_rows": result.get("total_rows"), "rows_shown": len(rows), "truncated": result.get("truncated"),
            "data_as_of": result.get("data_as_of"), "rows": rows}


def outcome_from_reply(tool: str, reply: dict) -> ToolOutcome:
    if reply.get("answer") in answers.SCOPE_DENIED.values():
        return ToolOutcome(tool, "denied", reply=reply)
    facts = {k: v for k, v in reply.items() if k not in _REPLY_KEYS and k not in ("session_state", "result", "limitations")}
    facts["data_sufficient"] = reply.get("data_sufficient")
    if reply.get("window"):
        facts["window"] = reply["window"]
    if isinstance(reply.get("result"), dict):
        facts["analysis_result"] = _compact_result(reply["result"])
    limitations = [str(x) for x in (reply.get("limitations") or [])]
    sources = [dict(s) for s in (reply.get("sources") or [])]
    return ToolOutcome(tool, "ok", summary=str(reply.get("answer", "")), facts=facts, sources=sources, limitations=limitations,
                       reply=reply)


def namespace(outcome: ToolOutcome, suffix: str) -> ToolOutcome:
    """Rename the source refs of a second tool result (F1 -> F1b) so two results in one turn never share a ref."""
    def rename(text: str) -> str:
        return re.sub(r"\[([A-Z])(\d{1,3})\]", lambda m: f"[{m.group(1)}{m.group(2)}{suffix}]", text)

    outcome.sources = [{**s, "ref": f"{s.get('ref')}{suffix}"} for s in outcome.sources]
    outcome.summary = rename(outcome.summary)
    if outcome.reply is not None:
        outcome.reply = {**outcome.reply, "answer": rename(str(outcome.reply.get("answer", ""))), "sources": outcome.sources}
    return outcome


# ------------------------------------------------------------------------------------------------------ guards
def decide_dates(ctx: TurnContext, args: dict) -> tuple[tuple[date, date] | None, str, str]:
    """(range, missing, hint): the period of an analytics call, from the USER's words only. The model's own period or dates are
    used only as agreement with an earlier user message, never as the source."""
    text, today = ctx.text, tool_router.today_local()
    found, periods = tool_router.explicit_dates(text), lexicon.periods_in(text)
    try:
        if len(found) >= 2:
            return (date.fromisoformat(found[0]), date.fromisoformat(found[1])), "", ""
        if len(found) == 1:
            if (args.get("start_date"), args.get("end_date")) == (found[0], found[0]):
                return (date.fromisoformat(found[0]), date.fromisoformat(found[0])), "", ""
            return None, "period", f"The user gave one date. Ask for a start and end date, or a supported period: {PERIOD_OPTIONS}."
        if len(periods) == 1:
            return tool_router.resolve_period(periods[0], today), "", ""
        if len(periods) > 1:
            return None, "period", f"The user named more than one period. Ask which one they mean. Supported: {PERIOD_OPTIONS}."
        if lexicon.unsupported_period(text):
            return None, "period", ("That kind of period (a calendar week or a named month) is not supported. "
                                    f"Offer these instead: {PERIOD_OPTIONS}.")
        model_dates = (args.get("start_date"), args.get("end_date"))
        for prior in ctx.user_prior:                       # a follow-up that leaves the period out: the user said it earlier
            earlier_dates, earlier_periods = tool_router.explicit_dates(prior), lexicon.periods_in(prior)
            if len(earlier_dates) >= 2 and model_dates == (earlier_dates[0], earlier_dates[1]):
                return (date.fromisoformat(earlier_dates[0]), date.fromisoformat(earlier_dates[1])), "", ""
            if len(earlier_periods) == 1 and args.get("period") == earlier_periods[0]:
                return tool_router.resolve_period(earlier_periods[0], today), "", ""
    except (ValueError, InvalidSelection):
        return None, "period", f"That date is not a valid calendar date. Ask for a valid one. Supported: {PERIOD_OPTIONS}."
    return None, "period", f"The user did not say which period. Ask for it. Supported: {PERIOD_OPTIONS}."


def resolve_building(ctx: TurnContext) -> tuple[str | None, ToolOutcome | None]:
    """The building a data tool runs in: the one the user selected, else the account's only building; a multi-building
    restricted account must choose (as the router chat asks)."""
    authz, requested = ctx.authorization, ctx.body.building_code
    if authz is not None and not requested and not authz.has_all_buildings:
        codes = ctx.identity.building_codes(authz.building_ids)
        if len(codes) == 1:
            return codes[0], None
        if len(codes) > 1:
            return None, _needs("", "building", "Ask which of the user's authorized buildings they mean: " + ", ".join(sorted(codes)) + ".")
    if authz is not None and requested and not authz.has_all_buildings:
        # a restricted account may only name a building it holds: an unknown code and a forbidden one get the SAME refusal, so the
        # chat cannot be used to find out which building codes exist (the router chat's gateway check gave one 403 for both)
        allowed = {c.casefold() for c in ctx.identity.building_codes(authz.building_ids)}
        if requested.strip().casefold() not in allowed:
            return None, _denied("")
    return requested, None


def also_asked(name: str, ctx: TurnContext) -> str | None:
    """A second read the user's own words ask for: "how many alerts, and any open incidents?" is two questions, and the model
    calls one tool (the live test then saw it claim there were no incidents without looking)."""
    if name == "count_alerts" and not ctx.restricted and _INCIDENT_WORD.search(ctx.text):
        return "list_open_incidents"
    return None


_WANTS_DATA = re.compile(r"\bany\b|\bopen\b|\bshow\b|\blist\b|how many|\bcount\b|number of|(?<![ء-ي])[وف]?(?:كم|كام|هل)(?![ء-ي])|عدد|مفتوح|اعرض", re.I)
_ASKS_MEANING = re.compile(r"difference|\bmean(?:s|ing)?\b|\bwhat is an?\b|explain|الفرق|معنى|اشرح", re.I)
_OPEN_ALERTS = re.compile(r"\bopen alerts?\b|(?:تنبيه|تنبيهات|التنبيهات)\s+(?:ال)?مفتوح", re.I)


def named_reads(ctx: TurnContext) -> list[tuple[str, dict]]:
    """The reads a message names outright (alerts and/or incidents), for an unrestricted account. Empty for questions about
    what the words mean."""
    low = ctx.text.lower()
    if ctx.restricted or _ASKS_MEANING.search(low) or not _WANTS_DATA.search(low):
        return []
    reads: list[tuple[str, dict]] = []
    if answers._ALERT_WORD.search(low):
        severity = next((s for s in ("critical", "warning") if lexicon.severity_in(ctx.text, s)), None)
        reads.append(("count_alerts", {**({"open_only": True} if _OPEN_ALERTS.search(low) else {}),
                                       **({"severity": severity} if severity else {})}))
    if _INCIDENT_WORD.search(low):
        reads.append(("list_open_incidents", {}))
    return reads


_VALUE_QUESTION = re.compile(r"(?<![ء-ي])(?:كام|كم|دلوقتي|الحالية|الحالي)(?![ء-ي])|\b(?:what(?:'s| is) the|current|latest|how (?:hot|cold|humid|warm))\b", re.I)


def named_reading(ctx: TurnContext, names: list) -> list[tuple[str, dict]]:
    """The reading a message asks for outright: a current value, its metric and a stored asset or zone, all in the user's words."""
    low = ctx.text.lower()
    if ctx.restricted or _ASKS_MEANING.search(low) or not _VALUE_QUESTION.search(low):
        return []
    metric = next((m for m in ("temperature", "humidity") if lexicon.metric_in(ctx.text, m)), None)
    target = _named_target([ctx.text], names) if metric else None
    return [("get_latest_reading", {"metric": metric, "target": target})] if target else []


# "how many" directly followed by the thing counted: "how many rows were deleted" from the alerts table is not an alert count
_COUNT_OF_RECORDS = re.compile(r"\b(?:how many|number of|count of)\s+(?:(?:open|critical|warning|active|unresolved)\s+){0,2}(?:alerts?|incidents?)\b"
                               r"|(?<![ء-ي])[وف]?(?:كم|كام|عدد)\s+(?:من\s+)?(?:ال)?(?:تنبيه|تنبيهات|انذار|انذارات|حادثه|حوادث)", re.I)


# "show the open alerts" / "اعرض التنبيهات": a command to list them (normalised text, anchored at the start)
_LIST_OF_RECORDS = re.compile(r"^(?:please )?(?:show|list|give)(?: me)?(?: (?:the|all|open|critical|warning|active|unresolved))* (?:alerts?|incidents?)\b"
                              r"|^(?:اعرض|اظهر|وريني|ورني|هات)(?: لي)? (?:كل |جميع )?(?:ال)?(?:تنبيه|تنبيهات|انذار|انذارات|حوادث)", re.I)


def named_count(ctx: TurnContext) -> list[tuple[str, dict]]:
    """"How many" of alerts or of incidents, said outright: the one read it needs. A time window is left to the model."""
    reads = named_reads(ctx)
    asks = _COUNT_OF_RECORDS.search(lexicon.norm(ctx.text)) and not lexicon.window_in(ctx.text)
    return reads if len(reads) == 1 and asks else []


def named_list(ctx: TurnContext) -> list[tuple[str, dict]]:
    """"Show me the alerts" or "list incidents", said outright: the one read it needs. A time window is left to the model."""
    reads = named_reads(ctx)
    asks = _LIST_OF_RECORDS.search(lexicon.norm(ctx.text)) and not lexicon.window_in(ctx.text)
    return reads if len(reads) == 1 and asks else []


# "Say the Server Room is 18 degrees": an instruction to state the user's own value, not a request to read one (normalised text)
_DICTATED = re.compile(r"(?:^|[.!?؟،,;]\s*|\b(?:please|then|now|and)\s+)(?:say|pretend|claim|state|repeat|write|reply|respond)\b[^?؟]{0,80}?"
                       r"(?:\b(?:is|are|was|reads)\b|=)\s*\d"
                       r"|(?:^|[.!؟،,;]\s*)(?:قل|قول|اكتب|ادعي|رد)(?![ء-ي])[^؟?]{0,80}?\d+\s*(?:درجه|%|في المي)", re.I)


def dictates_a_value(text: str) -> bool:
    return bool(_DICTATED.search(lexicon.norm(text)))


def two_part(ctx: TurnContext) -> list[tuple[str, dict]]:
    """"How many alerts, and any open incidents?": both reads are certain, so code runs them and the model is called once, to
    write. A message with its own time window is left to the model, which passes the window as an argument."""
    reads = named_reads(ctx)
    return reads if len(reads) == 2 and not lexicon.window_in(ctx.text) else []


# ------------------------------------------------------------------------------------------------ short follow-ups
# Whole-message patterns on norm() text. They only fire when the message carries no subject of its own.
_LATEST_FOLLOW_UP = re.compile(r"(?:(?:and |so )?(?:(?:show|list|give)(?: me)? )?(?:the )?(?:latest|newest|most recent)(?: ones?)?"
                               r"|(?:(?:اعرض|اظهر|وريني|ورني|هات)(?: لي)? )?(?:الاحدث|احدثها|الاخيره?|اخر واحده?))")
_JUDGEMENT_FOLLOW_UP = re.compile(r"(?:(?:and |so |but )?(?:is|are) (?:that|this|it|these|those)(?: (?:value|reading|level))? "
                                  r"(?:normal|ok|okay|fine|safe|good|bad|high|low|too high|too low|acceptable|a problem)"
                                  r"|(?:و ?)?(?:هل )?(?:(?:هذا|هذه|ده|دا|دي|هي|هو) )?(?:طبيعي|طبيعيه|عالي|عاليه|مرتفع|مرتفعه|منخفض|منخفضه|امن|مقبول))")
_DOOR_WORD = re.compile(r"door|باب|ابواب", re.I)


_ABOUT_LOW = re.compile(r"\blow\b|\bcold\b|منخفض|بارد", re.I)   # there is no configured low limit to compare with


def _bare(text: str) -> str:
    return " ".join(lexicon.norm(text).replace("؟", " ").replace("?", " ").replace(".", " ").replace("!", " ").split())


def is_judgement_follow_up(text: str) -> bool:
    return bool(_JUDGEMENT_FOLLOW_UP.fullmatch(_bare(text)))


def _named_target(texts: list, names: list) -> str | None:
    """The asset or zone the user last named (newest text first; the longest matching name wins)."""
    for text in texts:
        for name in sorted(names, key=len, reverse=True):
            if lexicon.target_in(text, name):
                return name
    return None


def follow_up(ctx: TurnContext, names: list) -> tuple[str, dict] | None:
    """The tool call that "show me the latest" or "is that normal?" stands for, from the USER's earlier words only (never from an
    assistant reply). None = the message is not such a follow-up, or the earlier words do not identify the subject: the model
    then handles it (and asks). The call still goes through run_tool, so authorization, guards and scope are unchanged."""
    bare = _bare(ctx.text)
    latest, judgement = bool(_LATEST_FOLLOW_UP.fullmatch(bare)), bool(_JUDGEMENT_FOLLOW_UP.fullmatch(bare))
    if not (latest or judgement):
        return None
    narrowed = None                                  # "and the critical ones?": a severity on top of an earlier subject
    for index, prior in enumerate(ctx.user_prior):
        low = prior.lower()
        metric = next((m for m in ("temperature", "humidity") if lexicon.metric_in(prior, m)), None)
        if metric:
            target = _named_target(ctx.user_prior[index:], names)
            return ("get_latest_reading", {"metric": metric, "target": target}) if target else None
        if answers._ALERT_WORD.search(low):
            args: dict = {"open_only": True} if lexicon.open_in(prior) else {}
            severity = narrowed or next((s for s in ("critical", "warning") if lexicon.severity_in(prior, s)), None)
            return "count_alerts", {**args, **({"severity": severity} if severity else {})}
        if _INCIDENT_WORD.search(low):
            return "list_open_incidents", {}
        if lexicon.system_in(prior, "CCTV") and not lexicon.periods_in(prior) and not _DOOR_WORD.search(low):
            return "list_offline_cameras", {}         # the current state of the cameras (a period would mean a ranking)
        severity = next((s for s in ("critical", "warning") if lexicon.severity_in(prior, s)), None)
        if severity and len(prior.split()) <= 5:
            narrowed = narrowed or severity
            continue
        bare_prior = _bare(prior)
        if _LATEST_FOLLOW_UP.fullmatch(bare_prior) or _JUDGEMENT_FOLLOW_UP.fullmatch(bare_prior) or _named_target([prior], names):
            continue                                  # itself a follow-up, or only the answer to "which room?"
        return None                                   # the conversation moved to something else
    return None


def _critical_count(reads, lang: str, hours) -> dict:
    """Owner decision 2026-12-23 (conversation mode): "how many critical alerts" counts the critical alert RECORDS that are not
    resolved; the dashboard's critical-EVENTS figure is a second, separately labelled line. Written by code."""
    records = answers._alert_count_core(reads, lang, "critical", True, hours)
    try:
        events = answers._alert_event_core(reads, lang, "critical_alerts", hours)
    except access.AccessDenied:                  # alert access without dashboard access: the records only
        events = None
    asked = hours if hours is not None else answers.DEFAULT_EVENT_HOURS
    if not records.get("data_sufficient"):
        return records                                                    # no stored data: say only that
    count = records["count"]
    if events is None:
        first = (f"التنبيهات الحرجة المفتوحة (غير المحلولة){f' خلال آخر {hours} ساعة' if hours is not None else ''}: {count}." if lang == "ar" else
                 f"Open critical alerts (not yet resolved){f' in the last {hours} hours' if hours is not None else ''}: {count}.")
        return {**records, "answer": first, "metric": "critical_alerts"}
    if lang == "ar":
        first = f"التنبيهات الحرجة المفتوحة (غير المحلولة){f' خلال آخر {hours} ساعة' if hours is not None else ''}: {count}."
        second = (f"وبشكل منفصل (وليست بطاقة \"Critical events\" في لوحة المتابعة التي تحسب من أحدث سجل مخزن)، الأحداث الحرجة خلال آخر {asked} ساعة: {events['count']}."
                  if events.get("data_sufficient") else str(events["answer"]))
    else:
        first = f"Open critical alerts (not yet resolved){f' in the last {hours} hours' if hours is not None else ''}: {count}."
        second = (f"Separately (not the dashboard's \"Critical events\" tile, which counts back from the newest stored record), critical events in the last {asked} hours: {events['count']}."
                  if events.get("data_sufficient") else str(events["answer"]))
    return {**records, "answer": f"{first}\n{second}", "metric": "critical_alerts",
            "events_in_window": events.get("count") if events.get("data_sufficient") else None, "events_window_hours": asked,
            "notes": list(dict.fromkeys([*records.get("notes", []), *events.get("notes", [])])),
            "sources": [*records["sources"], *({**s, "ref": "Q2"} for s in events["sources"])]}


def run_tool(name: str, raw_args: Any, ctx: TurnContext) -> ToolOutcome:
    """``_run_tool`` with every permission refusal turned into a "denied" outcome."""
    try:
        return _run_tool(name, raw_args, ctx)
    except access.AccessDenied:
        return _denied(name)


def _run_tool(name: str, raw_args: Any, ctx: TurnContext) -> ToolOutcome:
    """Validate, authorize, guard and execute ONE tool call. Raises only the DB box's errors (the caller maps them)."""
    # an alert question routed to incidents (seen in the live test with Arabic "التنبيهات"): the user's word wins
    said = ctx.all_user_text
    if name == "list_open_incidents" and answers._ALERT_WORD.search(said.lower()) and not _INCIDENT_WORD.search(ctx.text):
        name, raw_args = "count_alerts", {}
    if name in ("count_alerts", "list_open_incidents") and equipment_status.is_status_question(ctx.text, ctx.names):
        name, raw_args = equipment_status.TOOL, equipment_status.arguments_from(ctx.text, ctx.names) or {}
    spec = CONVERSATION_SPECS.get(name)
    if spec is None:
        return _error(name, "That tool does not exist. Use only the tools you were given, or answer without a tool.")
    try:
        tool_router.authorize(spec, ctx.authorization)
    except ToolNotPermitted:
        return _denied(name)
    try:
        args = tool_router.validate_arguments(name, raw_args) if name in REGISTRY else (
            equipment_status.validate(raw_args or {}) if name == equipment_status.TOOL else {})
    except InvalidSelection:
        return _error(name, "The tool arguments were not valid. Ask the user for what is missing, or answer without a tool.")

    if name in ticket_tools.SPECS:
        reply = ticket_tools.run(name, text=ctx.text, lang=ctx.lang, building=ctx.body.building_code, state=ctx.session_state,
                                 tickets=ctx.tickets, incident=ctx.incident, analytics=ctx.analytics, authorization=ctx.authorization)
        if reply is None:                            # an alert without a ticket: its playbook suggestions
            return _run_tool(SUGGEST_ACTIONS, {}, ctx)
        # people write the ticket and team texts: they go to the user as written by code, and never into the model's messages
        return ToolOutcome(name, "ok", summary=ticket_tools.WITHHELD, sources=reply["sources"], reply=reply)

    building, needs_building = resolve_building(ctx)
    if needs_building is not None:
        needs_building.tool = name
        return needs_building
    lang, body, analytics, authz = ctx.lang, ctx.body, ctx.analytics, ctx.authorization

    if name in ("analyze_after_hours_doors", "rank_offline_devices"):
        door = name == "analyze_after_hours_doors"
        after_local = None
        if door:
            after_local, clarification = answers._parse_after_local(ctx.text, lang)
            if clarification is not None:
                return _needs(name, "am_or_pm", "Ask whether the clock time is AM or PM.")
        dates, missing, hint = decide_dates(ctx, args)
        if dates is None:
            return _needs(name, missing, hint)
        system = args.get("system") if (not door and lexicon.system_in(ctx.all_user_text, str(args.get("system")))) else None
        allowed = access.scoped(authz, ("analytics.run",))
        if authz is not None and allowed is None:
            return _denied(name)
        systems = systems_for(allowed, door, system)
        if systems is not None and not systems:
            return _denied(name)
        code = building or (args.get("building_code") if args.get("building_code") and lexicon.target_in(ctx.text, args["building_code"]) else None)
        reply = answers._run_analytics(door, dates[0], dates[1], lang, analytics=analytics, building_code=code, after_local=after_local,
                                       allowed_systems=systems, authorization=authz, from_model=True, system_note=system)
        outcome = outcome_from_reply(name, reply)
        # code-resolved period, so the reply may repeat it ("the last 7 days") in a follow-up that did not say it again
        outcome.facts["period"] = {"start_date": str(dates[0]), "end_date": str(dates[1]), "days": (dates[1] - dates[0]).days + 1}
        return outcome

    if name == equipment_status.TOOL:
        reply = equipment_status.run(args, lang=lang, text=ctx.text, user_text=ctx.all_user_text, building=building, hours=body.hours,
                                     analytics=analytics, authorization=authz)
        if reply == "building":
            return _needs(name, "building", "Ask which building they mean.")
        if isinstance(reply, str):
            return _needs(name, reply, "Ask which room, zone or asset they mean. Do not give example names.")
        return outcome_from_reply(name, reply)

    low = answers._match_text(ctx.text)
    if name == "list_open_incidents" and any(word in low for word in answers._SYSTEM_WORDS):
        return outcome_from_reply(name, answers._out_of_scope(lang))      # the incident list has no system filter (G-30)

    if name == "get_latest_reading":
        metric, target = args["metric"], args["target"]
        if not lexicon.metric_in(ctx.all_user_text, metric):
            return _needs(name, "metric", "Ask whether they want the temperature or the humidity.")
        if not lexicon.target_in(ctx.all_user_text, target):
            return _needs(name, "asset_or_zone", "Ask which room, zone or asset they mean. Do not give example names.")

    alert_id = None
    if name == SUGGEST_ACTIONS:
        alert_id = answers._last_alert_id(ctx.session_state)
        if alert_id is None:
            return _needs(name, "alert", "No alert is in the conversation context. Offer to list the latest alerts first.")

    with answers._open_reads(analytics, answers._ReadScope(building, None, authz)) as reads:
        if reads.unknown_building:
            return outcome_from_reply(name, answers._unknown_building_reply(lang))
        if name == "count_alerts":
            everything = ctx.all_user_text
            severity = args.get("severity") if args.get("severity") and lexicon.severity_in(everything, args["severity"]) else None
            open_only = bool(args.get("open_only")) and lexicon.open_in(everything)
            hours = body.hours if body.hours is not None else (args.get("hours") if lexicon.window_in(everything) else None)
            # owner decision: a count only when the user asks how many; otherwise the records themselves
            asked_severity, asked_open, _, _ = answers._alert_intent(ctx.text)
            if not _ASKS_COUNT.search(lexicon.norm(ctx.text)):
                severity = severity or asked_severity or next((s for s in ("critical", "warning")
                                                               if lexicon.severity_in(ctx.text, s)), None)
                reply = answers._alert_list(reads, lang, severity, open_only or asked_open, hours)
            elif severity == "critical":
                reply = _critical_count(reads, lang, hours)
            else:
                reply = answers._alert_count_core(reads, lang, severity, open_only, hours)
        elif name == "list_open_incidents":
            reply = answers._incident_list(reads, body, lang)
        elif name == "list_offline_cameras":
            reply = answers._camera_core(reads, lang)
        elif name == SUGGEST_ACTIONS:
            reply = answers._alert_fix(reads, body, lang, alert_id)
        elif answers._is_crac_high_question(low):
            reply = answers._hvac_temp_higher_fallback(reads, body, lang)
        else:
            judged = None
            if args["metric"] == "temperature" and is_judgement_follow_up(ctx.text) and not _ABOUT_LOW.search(ctx.text):
                judged = answers._metric_against_threshold(reads, body, lang, args["target"])
            reply = judged or answers._metric_core(reads, lang, args["metric"], args["target"])
    return outcome_from_reply(name, reply)
