"""The ``get_equipment_status`` tool of the conversational chat (Chat box, private).

It states what the Equipment page states: the Analytics box's ``equipment_health`` (same statuses, reasons and window, and it
enforces the caller's building/system scope itself). Code writes the whole reply, names, figures, times and warnings; the model
only chooses the tool. Nothing is calculated here beyond counting the returned rows."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.boxes.analytics.api import AnalyticsAuthorizationError, AnalyticsBuildingNotFound, AnalyticsDataUnavailable
from app.boxes.chat.impl import access, answers, freshness, lexicon, tool_router
from app.boxes.config.api import SYSTEM_CODES

TOOL = "get_equipment_status"
MAX_LISTED = 10
DEFAULT_HOURS = 24                                     # the Equipment page's default window

SPEC = tool_router.ToolSpec(
    TOOL,
    "Equipment status (حالة الأجهزة / المعدات): the state the Equipment page shows (normal, warning, critical, unknown) with its "
    "reason, for one asset, a zone, a system or all equipment. Use it for 'what state is X in', 'is X working', 'any problems "
    "with the HVAC equipment', 'which assets are in zone X'. Not for temperature or humidity values, and not for which "
    "cameras are offline. Without a target it covers all equipment, so never ask which asset.",
    {"target": {"type": "string", "description": "Asset or zone name, only if the user wrote one"},
     "system": {"type": "string", "enum": list(SYSTEM_CODES), "description": "Only if the user named the system"},
     "hours": {"type": "integer", "description": "Look-back in hours, only if the user asked for a window"}},
    scoped_ok=True)

_STATUS = {"CRITICAL": ("Critical", "حرج"), "WARNING": ("Warning", "تحذير"), "UNKNOWN": ("Unknown", "غير معروف"), "OK": ("Normal", "طبيعي")}                 # the Equipment page's own labels
_SYSTEMS = {"HVAC": ("HVAC", "التكييف"), "ACCESS_CONTROL": ("Access control", "التحكم في الدخول"), "CCTV": ("CCTV", "الكاميرات"),
            "NETWORKING": ("Network", "الشبكات"), "FIRE_ALARM": ("Fire alarm", "إنذار الحريق")}
# the service's fixed reason sentences -> Arabic; a sentence not listed here is shown as the service wrote it
_REASONS_AR = (("active critical condition(s)", "حالات حرجة نشطة"), ("active warning condition(s)", "حالات تحذير نشطة"),
               ("warning event(s) in the window", "أحداث تحذيرية خلال الفترة"),
               ("No telemetry or heartbeat received in the window", "لم تصل قراءات أو نبضات خلال الفترة"),
               ("No telemetry or events have ever been recorded", "لم تُسجَّل أي قراءات أو أحداث على الإطلاق"),
               ("No warning or critical events", "لا توجد أحداث تحذيرية أو حرجة"))


def _status(code: str, lang: str) -> str:
    return _STATUS.get(code, (code, code))[lang == "ar"]


def _system(code: str, lang: str) -> str:
    return _SYSTEMS.get(code, (code, code))[lang == "ar"]


def _reason(text: str, lang: str) -> str:
    if lang == "en":
        return text
    for english, arabic in _REASONS_AR:
        if text == english:
            return arabic
        if text.endswith(" " + english):
            return f"{arabic}: {text[:-len(english) - 1]}"
    return text


def _time(value: Any) -> str:
    at = freshness.parse(value)
    return at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if at else "-"


def _reply(text: str, lang: str, sources: list | None = None, sufficient: bool = True, **extra: Any) -> dict:
    return answers._reply(text, lang, "DATABASE", True, sources or [], sufficient, extra=extra or None)


# "show the equipment status", "any problems with any device": all equipment is meant, so nothing has to be asked (norm() text)
_ASKS_ALL = re.compile(r"\b(?:equipment|assets?|devices?) (?:status|state|health)\b|\b(?:status|state|health) of (?:all |the |our )*(?:equipment|assets|devices)\b"
                       r"|\bproblems? with (?:any |the |our )*(?:\w+ )?(?:equipment|assets?|devices?)\b"
                       r"|حاله (?:ال)?(?:اجهزه|معدات)|مشاكل (?:في|ف) (?:اي )?(?:جهاز|الاجهزه|اجهزه|المعدات|معدات)")


def asks_all(text: str) -> bool:
    return bool(_ASKS_ALL.search(lexicon.norm(text)))


# ---- Arabic (Standard and Egyptian), matched on norm() text: hamza, ta marbuta and alef maqsura folded.
# A status question is an equipment SUBJECT plus a question about its CONDITION, and nothing that belongs to another read.
def _ar(words: str) -> re.Pattern:
    return re.compile(rf"(?<![ء-ي])(?:و|ف|ب|ل|لل|ال|وال|بال|فال|عال)?(?:{words})(?![ء-ي])")


_AR_SUBJECT = _ar(r"جهاز|اجهزه|اجهزتنا|اجهزتكم|معده|معدات|معداتنا|وحده|وحدات|ماكينه|ماكينات|مكن|تكييف|تكييفات|مكيف|مكيفات|تبريد|"
                  r"تشيلر|شيلر|مبرد|تكيف|انظمه|نظام|منظومه|سيستم|شبكه|شبكات|سويتشات|باب|ابواب|كاميرا|كاميرات|انذار الحريق|الحريق|"
                  r"اكسس كنترول|التحكم في الدخول|مبني")
_AR_CONDITION = _ar(r"حاله|حالتها|حالته|حالتهم|حالات|وضع|وضعها|وضعه|وضعهم|اوضاع|اخبار|اخبارها|اخباره|عامل ايه|عامله ايه|عاملين ايه|"
                    r"تمام|كويس|كويسه|كويسين|سليم|سليمه|سليمين|شغال|شغاله|شغالين|يعمل|تعمل|يعملون|بيشتغل|بتشتغل|مشكله|مشاكل|عطل|اعطال|"
                    r"عطلان|عطلانه|عطلانين|معطل|معطله|بايظ|بايظه|خربان|خربانه|تعبان|تعبانه|حرج|حرجه|تحذير|خطر|طبيعي|طبيعيه|صحه|سلامه|مالها|ماله|"
                    r"فيها حاجه|فيه حاجه|عامل اي|عامله اي|طمن\w*|اطمن\w*|تطمن\w*|نطمن\w*|اطمينان|اطمئنان")
# a fault said of "something" ("is something broken?") is about equipment although no equipment is named
_AR_FAULT = _ar(r"بايظ|بايظه|عطلان|عطلانه|خربان|خربانه|معطل|معطله")
_AR_SOMETHING = _ar(r"حاجه|شي|شيء")
_AR_HOW = re.compile(r"(?<![ء-ي])كيف(?! (?:حال|وضع))(?![ء-ي])")
# other reads and non-questions about state: records, readings, door events, outages over time, explanations and procedures
_AR_OTHER = _ar(r"تنبيه|تنبيهات|انذارات|حادث|حادثه|حوادث|حراره|رطوبه|درجه|درجات|اتفتح|اتفتحت|فتحت|بعد الشغل|بعد ساعات العمل|"
                r"اكتر|اكثر|فصل|فصلت|فاصل|فاصله|فاصلين|قطع|قطعت|مقطوع|مقطوعه|متصل|متصله|اوفلاين|يعني ايه|ما هو|ما هي|ما معني|الفرق|ازاي|طريقه|"
                r"صيانه دوريه|استهلاك|تقرير")
_CAMERA = _ar(r"كاميرا|كاميرات")
_STATE_NOUN = _ar(r"حاله|حالتها|حالته|حالتهم|وضع|اخبار|اخبارها|اخباره|عطل|اعطال|مشكله|مشاكل|عامل ايه|عامله ايه")


def is_status_question(text: str, names: list[str]) -> bool:
    """An Arabic question about the condition of equipment. ``names``: stored asset and zone names (a named one is a subject).
    Cameras alone ("are the cameras working?") stay with the camera read unless the user asks for their state or faults."""
    said = lexicon.norm(text)
    if not re.search(r"[\u0600-\u06ff]", said) or _AR_OTHER.search(said) or _AR_HOW.search(said) or not _AR_CONDITION.search(said):
        return False
    if _AR_SOMETHING.search(said) and _AR_FAULT.search(said):
        return True
    named = any(lexicon.norm(n) in said for n in names) or any(a in said for k, al in lexicon.TARGET_ALIASES.items() for a in al)
    if not named and not _AR_SUBJECT.search(said):
        return False
    return not (_CAMERA.search(said) and not named and not _STATE_NOUN.search(said))


def arguments_from(text: str, names: list[str]) -> dict | None:
    """The tool arguments for a status question, from the user's words only. None: the words narrow the read in a way code does
    not parse (several names, an unstated number of days), so the model is left to read them."""
    said = lexicon.norm(text)
    found = sorted({n for n in names if lexicon.norm(n) in said}
                   | {n for n in names for k, al in lexicon.TARGET_ALIASES.items() if n.lower() == k and any(a in said for a in al)},
                   key=len, reverse=True)
    found = [n for i, n in enumerate(found) if not any(n in other for other in found[:i])]
    if len(found) > 1:
        return None
    args: dict = {"target": found[0]} if found else named_system(text)
    if lexicon.window_in(text):
        hours = re.search(r"(\d{1,3})\s*(?:ساعه|hours?\b)", said)
        if not hours or not 1 <= int(hours[1]) <= 168:
            return None
        args["hours"] = int(hours[1])
    return args


def may_name_something(text: str) -> bool:
    """The message may name an asset or zone: Latin letters or digits beyond the system words, or a known Arabic alias."""
    said = lexicon.norm(text)
    rest = re.sub(r"\b(?:hvac|cctv|bms)\b", " ", said)
    return bool(re.search(r"[a-z0-9]{2,}", rest)) or any(a in said for al in lexicon.TARGET_ALIASES.values() for a in al)


def named_system(text: str) -> dict:
    """The one system the user named, as the tool argument; nothing when none or several are named."""
    found = [code for code in SYSTEM_CODES if lexicon.system_in(text, code)]
    return {"system": found[0]} if len(found) == 1 else {}


def validate(args: Any) -> dict:
    """Closed arguments. Raises ``tool_router.InvalidSelection``."""
    if not isinstance(args, dict):
        raise tool_router.InvalidSelection("arguments must be an object")
    args = {k: v for k, v in args.items() if v not in (None, "")}
    if set(args) - set(SPEC.properties):
        raise tool_router.InvalidSelection("unexpected arguments")
    clean: dict = {}
    if "target" in args:
        target = args["target"]
        if not isinstance(target, str) or len(target) > 64 or not tool_router._TARGET.fullmatch(target.strip() or "%"):
            raise tool_router.InvalidSelection("target must be a plain asset or zone name")
        clean["target"] = target.strip()
    if "system" in args:
        system = str(args["system"]).strip().upper()
        if system not in SYSTEM_CODES:
            raise tool_router.InvalidSelection("unknown system")
        clean["system"] = system
    if "hours" in args:
        hours = args["hours"]
        hours = int(hours) if isinstance(hours, str) and hours.strip().isdigit() else hours
        if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 168:
            raise tool_router.InvalidSelection("hours must be an integer from 1 to 168")
        clean["hours"] = hours
    return clean


def _matching(items: list[dict], target: str) -> tuple[list[dict], bool]:
    """(the assets meant by ``target``, ambiguous). An exact asset name wins, then an exact zone (all its assets), then a part
    of a name; a part that fits several different names is ambiguous."""
    wanted = lexicon.norm(target)
    for key in ("name", "zone"):
        if found := [i for i in items if lexicon.norm(i[key]) == wanted]:
            return found, False
    zones = [i for i in items if wanted in lexicon.norm(i["zone"])]
    names = [i for i in items if wanted in lexicon.norm(i["name"])]
    if zones and len({i["zone"] for i in zones}) == 1:
        return zones, False
    return names or zones, len(names or zones) > 1


def run(args: dict, *, lang: str, text: str, user_text: str, building: str | None, hours: int | None, analytics: Any,
        authorization: Any) -> dict | str:
    """The reply dict, or the name of what is missing (the caller then asks for it). Raises ``access.AccessDenied`` and the
    DB box's errors."""
    allowed = access.scoped(authorization, access.TOOL_PERMISSIONS[TOOL])
    if authorization is not None and allowed is None:
        raise access.AccessDenied(TOOL)
    target = args.get("target")
    if target and not lexicon.target_in(user_text, target):
        return "asset_or_zone"                          # a name the user never wrote is not looked up
    system = args.get("system") if args.get("system") and lexicon.system_in(user_text, args["system"]) else None
    window = hours if hours is not None else (args.get("hours") if lexicon.window_in(user_text) else None) or DEFAULT_HOURS
    try:
        data = analytics.equipment_health(window, system_code=system, building_code=building, authorization=allowed)
    except AnalyticsAuthorizationError as exc:
        if getattr(exc, "code", "") == "BUILDING_SCOPE_REQUIRED":
            return "building"
        raise access.AccessDenied(TOOL) from exc
    except AnalyticsBuildingNotFound:
        return answers._unknown_building_reply(lang)
    except AnalyticsDataUnavailable:
        return _reply("The database has no telemetry or events, so I cannot state any equipment status." if lang == "en"
                      else "لا توجد قراءات أو أحداث في قاعدة البيانات، لذلك لا أستطيع تحديد حالة أي جهاز.", lang, sufficient=False)

    items = data["items"]
    if target:
        items, ambiguous = _matching(items, target)
        if ambiguous:
            names = ", ".join(sorted({i["name"] for i in items})[:MAX_LISTED])
            return _reply(f"Several assets match \"{target}\": {names}. Which one do you mean?" if lang == "en"
                          else f"أكثر من جهاز يطابق \"{target}\": {names}. أي جهاز تقصد؟", lang, sufficient=False)
    if not items:
        if target:
            return _reply("I couldn't match that name to an asset you can access. Try the name as the Equipment page shows it."
                          if lang == "en" else "لم أتمكن من مطابقة هذا الاسم مع جهاز متاح لك. جرّب الاسم كما يظهر في صفحة الأجهزة.",
                          lang, sufficient=False)
        return _reply("I found no equipment matching that in what you can access." if lang == "en"
                      else "لم أجد أجهزة مطابقة ضمن ما يمكنك الاطلاع عليه.", lang, sufficient=False)

    start, end = _time(data["start"]), _time(data["last"])
    head = (f"Equipment status from {start} to {end} (the last {window} h of stored data)" if lang == "en"
            else f"حالة الأجهزة من {start} إلى {end} (آخر {window} ساعة من البيانات المخزنة)")
    order = list(_STATUS)
    rows = sorted(items, key=lambda i: (order.index(i["status"]) if i["status"] in order else 0, i["name"]))
    named = target is not None
    listed = rows[:MAX_LISTED] if named else [r for r in rows if r["status"] != "OK"][:MAX_LISTED]
    counts = ", ".join(f"{sum(i['status'] == s for i in items)} {_status(s, lang)}" for s in order
                       if any(i["status"] == s for i in items))
    lines, sources = [], [{"ref": "S1", "text": f"Equipment page rules, {start} to {end}, {len(items)} assets"}]
    for number, row in enumerate(listed, start=2):
        last = f"{'last data' if lang == 'en' else 'آخر بيانات'} {_time(row['last_seen'])}" if row.get("last_seen") else (
            "no data recorded" if lang == "en" else "لا توجد بيانات مسجلة")
        # the header already gives the window's end: repeat a time only for an asset whose data stops somewhere else
        shown = "" if row.get("last_seen") and _time(row["last_seen"]) == end else f"; {last}"
        lines.append(f"- [S{number}] {row['name']} ({_system(row['system'], lang)}, {row['zone']}): {_status(row['status'], lang)} - "
                     f"{_reason(row['reason'], lang)}{shown}")
        sources.append({"ref": f"S{number}", "text": f"{row['name']}: {row['status']}, {row['reason']}, {last}"})
    total = (f"{len(items)} {'asset' if len(items) == 1 else 'assets'}: {counts}" if lang == "en" else f"عدد الأجهزة {len(items)}: {counts}")
    body = [f"{head}. {total} [S1].", *lines]
    hidden = len([r for r in rows if named or r["status"] != "OK"]) - len(listed)
    if hidden > 0:
        body.append(f"{hidden} more are not listed here; the Equipment page shows all of them." if lang == "en"
                    else f"أجهزة أخرى غير مذكورة هنا: {hidden}. صفحة الأجهزة تعرضها كلها.")

    # the window ends at the newest stored record, which may be long ago: say so
    with answers._open_reads(analytics, answers._ReadScope(building, None, authorization)) as reads:
        info = reads.data_freshness()
    note = freshness.feed_note(info, lang, {r["system"] for r in items})
    if note is None and named and len(items) == 1 and items[0].get("last_seen"):
        note = freshness.record_note(items[0]["last_seen"], "telemetry", lang, info)
    return _reply("\n".join(body), lang, sources, result={"tool": "equipment.status", "rows": [
        {k: r[k] for k in ("name", "system", "zone", "status", "reason")} for r in rows]}, **({"notes": [note]} if note else {}))
