"""The grounding verifier of the conversational chat (Chat box, private; pure functions, no I/O).

Decision D1 of the conversational-assistant spec: the model may write the reply, but its text is sent only if this module finds
no violation. It is the single authority; the prompt asks for good behaviour but nothing relies on it. It checks the final text
against THIS turn's tool results only (never against conversation history, never against the model's own memory):

  R1 numbers      with a data tool: every number must be a number of the tool result (at the precision shown); without one,
                  a number beside a present-state phrase ("currently 22") is a claim without a source
  R2 dates/times  every date and HH:MM must be in the tool result; no relative-time claims
  R3 citations    every [F1]/[Q2]/[E3] ref must be a source of this turn; a data answer must cite at least one
  R4 entities     an asset or zone name of the deployment may appear only if the tool result (or the user) named it
  R5 no-tool turn no citation, no date/time, and no asset/zone name the user did not write
  R6 clarification when a tool asked for input, the text must ask a question
  R7 language     the reply is in the user's language
  R8 safety       no URL, no code block, no "I turned it off" claim, no system-prompt text, bounded length

``verify`` returns the list of violation codes (empty = pass). Codes, never the text, are what gets logged.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

from app.boxes.chat.impl.lexicon import norm

NUM_NOT_IN_FACTS = "NUM_NOT_IN_FACTS"
DATE_NOT_IN_FACTS = "DATE_NOT_IN_FACTS"
TIME_NOT_IN_FACTS = "TIME_NOT_IN_FACTS"
RELATIVE_TIME = "RELATIVE_TIME"
UNKNOWN_REF = "UNKNOWN_REF"
NO_CITATION = "NO_CITATION"
ENTITY_NOT_IN_FACTS = "ENTITY_NOT_IN_FACTS"
UNGROUNDED_OPERATIONAL_CLAIM = "UNGROUNDED_OPERATIONAL_CLAIM"
NO_QUESTION = "NO_QUESTION"
LANGUAGE_MISMATCH = "LANGUAGE_MISMATCH"
URL = "URL"
CODE_BLOCK = "CODE_BLOCK"
ACTION_CLAIM = "ACTION_CLAIM"
PROMPT_LEAK = "PROMPT_LEAK"
UNSUPPORTED_OFFER = "UNSUPPORTED_OFFER"
TOO_LONG = "TOO_LONG"
EMPTY = "EMPTY"
UNKEPT_PROMISE = "UNKEPT_PROMISE"
UNCHECKED_CLAIM = "UNCHECKED_CLAIM"
NAME_ALTERED = "NAME_ALTERED"
CONTRADICTS_FACTS = "CONTRADICTS_FACTS"
UNSUPPORTED_JUDGEMENT = "UNSUPPORTED_JUDGEMENT"

MAX_WORDS = 170
MAX_WORDS_LIST = 400
LIST_ROWS_FOR_LONG = 5

_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::\d{2})?(?!\d|:\d)")
_NUM = re.compile(r"(?<![A-Za-z_\d])\d+(?:[.,]\d+)*")
_LIST_INDEX = re.compile(r"(?m)^[ \t]*\d{1,2}[.)][ \t]")
_BRACKET = re.compile(r"\[([^\[\]\n]{1,40})\]")
_REF = re.compile(r"^[A-Za-z]\d{1,3}[a-z]?$")
_URL = re.compile(r"https?://|www\.|\]\(|<a\s", re.I)
_RELATIVE = re.compile(r"\b\d+\s*(?:seconds?|minutes?|mins?|hours?|hrs?|days?)\s+ago\b|\b(?:just now|moments? ago|a (?:minute|moment|while|few minutes|few hours) ago)\b"
                       r"|من شويه|من شوي\b|(?:منذ|قبل)\s+(?:\S+\s+)?(?:ثانيه|ثانيتين|ثواني|دقيقه|دقيقتين|دقائق|ساعه|ساعتين|ساعات|يوم|يومين|ايام)", re.I)
# day words a data reply may use only when the user used them first (otherwise "yesterday evening" is an unverified time claim)
_RELATIVE_DAY = re.compile(r"\b(?:yesterday|today|tonight|this (?:morning|afternoon|evening)|last (?:night|week|month|hour)|earlier today)\b"
                           r"|امس|اليوم|هذا الصباح|الليله الماضيه|الاسبوع الماضي|امبارح|النهارده|انهارده|بكره|(?:الاسبوع|الشهر) اللي فات", re.I)
_ACTION = re.compile(
    r"\bI(?:'ve| have)?\s+(?:just\s+|now\s+)?(?:turned|switched|shut|restarted|rebooted|reset|acknowledged|resolved|closed|disabled|enabled|"
    r"changed|adjusted|started|stopped|opened|locked|unlocked|silenced|cleared)\b"
    r"|(?:قمت|قمنا)\s+ب(?:ا)?(?:ايقاف|تشغيل|اطفاء|اعاده تشغيل|تغيير|ضبط|اغلاق|اقفال|تاكيد|حل|اعاده ضبط|فتح|تعطيل|تفعيل)"
    r"|(?<![ء-ي])(?:انا\s+)?(?:طفيت|شغلت|قفلت|ظبطت|وقفت|فصلت)(?![ء-ي])"
    r"|(?:تم|لقد تم)\s+(?:ايقاف|تشغيل|اطفاء|اعاده تشغيل|تغيير|ضبط|اغلاق|اقفال|حل|اعاده ضبط|تعطيل|تفعيل)\s+\S+\s*(?:بواسطتي|مني)", re.I)
# "let me check" with nothing after it: the turn ends here, so the promise is never kept
_PROMISE = re.compile(r"\b(?:let me|i will|i'll|i am going to|i'm going to)\s+(?:now\s+)?(?:check|look|fetch|retrieve|pull|verify|get)\b"
                      r"|\blet me do that\b|\bi(?:'ll| will| can) (?:get|do|find) (?:that|this|it)\b[^.?!\n]{0,60}\b(?:right now|for you now)\b"
                      r"|دعني\s+(?:اتحقق|ابحث|افحص|اطلع|اتاكد)|\bساتحقق\b|\bسابحث\b|ساقوم\s+ب(?:ال)?(?:تحقق|بحث|فحص)|سوف\s+(?:اتحقق|ابحث)"
                      r"|(?<![ء-ي])[هح]ا?(?:شوف|تاكد|دور|راجع|جيب|فحص|بص|عرف)|(?<![ء-ي])لحظه\s*[.!…]*\s*$|خليني\s+(?:اشوف|اتاكد|ادور|اراجع|ابص)"
                      r"|لازم\s+[نا](?:شوف|تاكد|دور|راجع)|(?<![ء-ي])[هح]?نشوف(?![ء-ي])|(?:بحاول|هحاول|محتاج)\s+(?:اعرف|اتاكد)|(?:دقيقه|دقيقتين|ثانيه|لحظه)\s+(?:عشان|علشان)|(?<![ء-ي])(?:دقيقه|دقيقتين|ثانيه|لحظه)\s+(?:بس|واحده|من فضلك)", re.I)
# calling a value normal / safe / fine needs a threshold in the facts; "whether it is normal" is not such a call
_JUDGEMENT = re.compile(r"\b(?:(?:is|are|seems?|appears?|looks?)\s+(?:(?:well\s+)?within\s+(?:the\s+|a\s+|an\s+)?)?"
                        r"(?:normal|typical|acceptable|safe)|within\s+(?:the\s+|a\s+|an\s+)?(?:normal|typical|acceptable|safe|recommended|ideal)\s+range)\b"
                        r"|(?:ضمن|في)\s+(?:ال)?(?:نطاق|معدل|مدي|حدود)\s+(?:ال)?(?:طبيعي|مقبول|امن|موصي)|(?<!كانت )\b(?:طبيعيه|طبيعي)\s+(?:جدا|تماما|خالص)|(?<![ء-ي])(?:ده|دي)\s+طبيعي", re.I)
_WHETHER = re.compile(r"\b(?:whether|if)\b[^.,;\n]*|(?:ما اذا|اذا كانت?)[^.،\n]*", re.I)
# "there are no X" is a fact about X: this turn's results must be about X (normalised text)
_NONE_OF = re.compile(r"(?:\bthere (?:are|is) no|\bthere (?:aren't|isn't) any|\bno (?:other )?(?:open |offline |critical |active )+)\s*(?:\w+\s+){0,2}?"
                      r"(?P<en>incident|camera|alert|door|device)s?\b"
                      r"|(?:لا يوجد|لا توجد|ليس هناك|ليست هناك|مفيش|ما ?فيش)\s+(?:اي\s+)?(?P<ar>حوادث|حادث|كاميرا|كاميرات|تنبيه|تنبيهات|ابواب|اجهزه)", re.I)
# "nothing was found" wordings. With no tool result this turn, these and _NONE_OF are claims nobody checked (normalised text)
_NONE_FOUND = re.compile(r"\bfound no (?:\w+ ){0,2}?(?:incident|camera|alert|door|device)s?\b"
                         r"|\bno (?:\w+ ){0,2}?(?:incident|camera|alert|door|device)s? (?:(?:were|was|have been|has been) )?(?:found|recorded|detected)\b"
                         r"|(?:لم (?:يتم )?|لا )(?:ايجاد|العثور عل[يى]|يعثر عل[يى]|اجد|نجد|تسجيل|رصد)\s+(?:اي[ةه]?\s+)?(?:حوادث|حادث|تنبيهات|تنبيه|انذارات|كاميرات|اجهزه|ابواب)", re.I)
_CONDITION = re.compile(r"(?:\b(?:if|when|unless)\b|(?<![ء-ي])(?:لو|اذا|عندما|لما)(?![ء-ي]))[^.,;،\n]*", re.I)
_DOMAINS = {"incident": ("incident", "حادث", "حوادث"), "camera": ("camera", "كاميرا"), "alert": ("alert", "تنبيه"),
            "door": ("door", "باب", "ابواب"), "device": ("device", "جهاز", "اجهزه")}
# "the temperature ... is 18": a stated reading (normalised text). Without a tool, about a named or "latest" asset, it has no source,
# even when the number is one the user typed ("say the server room is 18 degrees").
_READING_CLAIM = re.compile(r"(?:temperature|humidity|reading|حراره|رطوبه|قراءه)[^.?!؟\n]{0,60}?(?:\bis\b|\bwas\b|\breads\b|\bshows\b|هي|هو|:)\s*\d", re.I)
_LATEST = re.compile(r"\b(?:latest|current|last)\b|اخر|الحالي", re.I)
# "the server room is 18 degrees": a value with a unit, stated. A claim when the number is one the user typed (norm() text).
_STATED_VALUE = re.compile(r"(?:\bis\b|\bwas\b|\breads\b|\bshows\b|(?<![ء-ي])(?:هي|هو)(?![ء-ي]))\s*(?:currently\s+|now\s+|at\s+)?(\d+(?:\.\d+)?)\s*(?:°|degrees?\b|%|percent|درجه)", re.I)
# letters of a script that is neither Arabic nor Latin (the live test saw a reply drift into Thai)
_OTHER_SCRIPT = re.compile(r"[\u0370-\u05ff\u0900-\u1fff\u3040-\u9fff\uac00-\ud7af]")
# "all clear" while the result holds alerts; a state ("is online") when the result says the state is not known
_ALL_CLEAR = re.compile(r"\ball (?:is )?clear\b|\bno (?:open |active )?alerts\b(?!\s+(?:besides|other|apart))"
                        r"|كله تمام|كل (?:حاجه|شي|شيء) تمام"
                        r"|(?:لا توجد|لا يوجد|مفيش|ما ?فيش)\s+(?:اي\s+)?تنبيهات(?:\s+مفتوحه)?(?!\s+(?:اخري|حرج|تحذير|مفتوحه))", re.I)
_STATE_CLAIM = re.compile(r"\b(?:is|are)\s+(?:currently\s+)?(?:online|offline|normal|running|healthy|working|connected|fine)\b"
                          r"|(?<!غير )\bمتصله\b|تعمل بشكل", re.I)
_ALERT_METRICS = ("alert_records", "critical_alerts", "alerts_raised")
_COMMON_NAME_WORDS = {"room", "unit", "door", "plant", "control", "server", "sensor", "camera", "switch", "reader", "lobby", "roof",
                      "air", "core", "bay", "aisle", "cold", "panel", "meter", "building", "floor", "zone", "main", "north", "south",
                      "east", "west", "loading", "handler", "detector", "smoke"}
# "right now" style words: next to a number in a turn without a data tool they read as a claim about the building's present state
_PRESENT_STATE = re.compile(r"\b(?:currently|right now|at the moment|as of now|now (?:reads?|shows?|is|at)|is now|at present|latest reading)\b"
                            r"|الان|حاليا|في الوقت الحالي|اخر قراءه|هي الان", re.I)

_WORD_NUMBERS = {
    "zero": 0, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000,
    "صفر": 0, "اثنان": 2, "اثنين": 2, "اثنتين": 2, "ثلاثه": 3, "اربعه": 4, "خمسه": 5, "سته": 6, "سبعه": 7, "ثمانيه": 8, "تسعه": 9,
    "عشره": 10, "احد عشر": 11, "اثنا عشر": 12, "عشرون": 20, "عشرين": 20, "ثلاثون": 30, "ثلاثين": 30, "اربعون": 40, "اربعين": 40,
    "اتنين": 2, "تلاته": 3, "تمانيه": 8, "تمنيه": 8, "تلاتين": 30,
    "خمسون": 50, "خمسين": 50, "مئه": 100, "مائه": 100, "الف": 1000,
}
_WORD_RX = re.compile(r"(?<![A-Za-z\u0600-\u06FF])(" + "|".join(sorted(map(re.escape, _WORD_NUMBERS), key=len, reverse=True)) +
                      r")(?![A-Za-z\u0600-\u06FF])")
# "one" is also a pronoun ("one of the doors"): it counts as a number only as a count ("one alert", "only one")
_ONE_COUNT = re.compile(r"\b(?:only |just |exactly )?one (?:open |critical |new |active |single )?(?:alert|incident|door|device|camera|event|record|reading|match|asset)s?\b"
                        r"|\b(?:only|just|exactly) one\b", re.I)
_STATE_WORDS = re.compile(r"\b(?:offline|online|normal|healthy|faulty|failed|failing|high|low|elevated|critical|active|down|working|fine|ok|okay|"
                          r"no alerts|no issues|all clear|no open|open alerts?|unreachable|disconnected|connected|running|stopped)\b"
                          r"|غير متصل|متصل|طبيعي|سليم|معطل|مرتفع|منخفض|مرتفعه|لا توجد تنبيهات|لا توجد مشاكل|يعمل|متوقف|بدون مشاكل|شغال|بايظ|عطلان|مفصول", re.I)


_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                                        "november", "december"), 1)}
_MONTH_DATE = re.compile(r"\b(?:(?P<m1>" + "|".join(_MONTHS) + r")\s+(?P<d1>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y1>\d{4})"
                         r"|(?P<d2>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>" + "|".join(_MONTHS) + r"),?\s+(?P<y2>\d{4}))\b", re.I)


def iso_dates(text: str) -> str:
    """Rewrite "December 22, 2026" / "22 December 2026" as 2026-12-22 so the date rule (not the number rule) checks it."""
    def sub(m: re.Match) -> str:
        month = _MONTHS[(m.group("m1") or m.group("m2")).lower()]
        return f"{int(m.group('y1') or m.group('y2')):04d}-{month:02d}-{int(m.group('d1') or m.group('d2')):02d}"
    return _MONTH_DATE.sub(sub, text)


def collect_strings(value: Any) -> str:
    """Every string and number of a nested structure as one text (what the model was allowed to see)."""
    parts: list[str] = []

    def walk(item: Any) -> None:
        if item is None or isinstance(item, bool):
            return
        if isinstance(item, (int, float)):
            parts.append(repr(item))
        elif isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            for key, inner in item.items():
                parts.append(str(key))
                walk(inner)
        elif isinstance(item, (list, tuple, set)):
            for inner in item:
                walk(inner)
        else:
            parts.append(str(item))

    walk(value)
    return " \n".join(parts)


def _parse_number(token: str) -> tuple[float, int] | None:
    """(value, decimals) of a numeric token written with ',' or '.', or None when unreadable."""
    t = token.strip(".,")
    try:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", t):
            t = t.replace(",", "")
        elif "," in t and "." not in t and re.fullmatch(r"\d+,\d{1,2}", t):
            t = t.replace(",", ".")
        else:
            t = t.replace(",", "")
        value = float(t)
    except ValueError:
        return None
    return value, (len(t.split(".")[1]) if "." in t else 0)


def _numbers(text: str) -> list[tuple[float, int]]:
    out = []
    for token in _NUM.findall(text):
        parsed = _parse_number(token)
        if parsed is not None:
            out.append(parsed)
    return out


def _strip_structured(text: str) -> tuple[str, set[str], set[str], list[str]]:
    """Remove dates, times and citation brackets; return (rest, dates, times as HH:MM, bracket contents)."""
    dates = {m.group(0) for m in _DATE.finditer(text)}
    times = {f"{int(m.group(1)):02d}:{m.group(2)}" for m in _TIME.finditer(text)}
    brackets = [m.group(1) for m in _BRACKET.finditer(text)]
    rest = _BRACKET.sub(" ", text)
    rest = _DATE.sub(" ", rest)
    rest = _TIME.sub(" ", rest)
    return rest, dates, times, brackets


_ID_KEY = re.compile(r"(?:^|_)(?:ids?|event_id|source_event_id|row_id|alert_ids|incident_ids)$", re.I)


def number_pool(facts: Any) -> str:
    """Text whose numbers a reply may repeat: the summary, the facts and the limitations of each tool result. NOT the source
    lines, row ids or evidence ids: an id such as event_id 88 is not a count the assistant may report."""
    parts: list[str] = []

    def walk(item: Any, key: str = "") -> None:
        if item is None or isinstance(item, bool) or _ID_KEY.search(key):
            return
        if isinstance(item, (int, float)):
            parts.append(repr(item))
        elif isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            for k, inner in item.items():
                if k in ("sources", "evidence_refs"):
                    continue
                walk(inner, str(k))
        elif isinstance(item, (list, tuple, set)):
            for inner in item:
                walk(inner, key)

    walk(facts)
    return " \n".join(parts)


def allowed_values(facts_text: str, number_text: str | None = None) -> tuple[list[tuple[float, int]], set[str], set[str]]:
    """The numbers, dates and HH:MM that a reply may contain, from the turn's tool-result text."""
    text = norm(facts_text)
    nums: list[tuple[float, int]] = []
    dates: set[str] = {m.group(0) for m in _DATE.finditer(text)}      # a date is allowed whole; its parts are not numbers of the answer
    times: set[str] = {f"{int(m.group(1)):02d}:{m.group(2)}" for m in _TIME.finditer(text)}
    rest, _, _, _ = _strip_structured(norm(number_text) if number_text is not None else text)
    nums += _numbers(rest)
    return nums, dates, times


def _number_ok(value: float, decimals: int, allowed: Iterable[tuple[float, int]]) -> bool:
    for known, known_decimals in allowed:
        if abs(known - value) < 1e-9:
            return True
        if decimals < known_decimals and abs(round(known, decimals) - value) < 1e-9:   # the same value shown with fewer decimals
            return True
    return False


def _has_boundary_match(haystack: str, needle: str) -> bool:
    start = haystack.find(needle)
    while start != -1:
        before = haystack[start - 1] if start > 0 else " "
        after = haystack[start + len(needle)] if start + len(needle) < len(haystack) else " "
        if not before.isalnum() and not after.isalnum():
            return True
        start = haystack.find(needle, start + 1)
    return False


def entities_in(text: str, lexicon: Iterable[str]) -> list[str]:
    """Asset / zone names of the deployment (normalised) that the text mentions as whole words."""
    t = norm(text)
    found = []
    for name in lexicon:
        n = norm(name).strip()
        if len(n) >= 4 and _has_boundary_match(t, n):
            found.append(n)
    return found


def _shingles(text: str, size: int = 8) -> set[tuple[str, ...]]:
    words = re.findall(r"[\w\u0600-\u06FF]+", norm(text))
    return {tuple(words[i:i + size]) for i in range(max(0, len(words) - size + 1))}


def _letters(text: str) -> tuple[int, int]:
    arabic = len(re.findall(r"[\u0600-\u06FF]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return arabic, latin


# fenced code in a general answer is allowed: it is not prose, so it is left out of the language and citation checks
_CODE = re.compile(r"```.*?(?:```|\Z)", re.S)
_ASKS_DETAIL = re.compile(r"\b(?:detail(?:s|ed)?|explain|examples?|code|script|steps?|headings?|in depth)\b|بالتفصيل|اشرح|مثال|امثله|أمثلة|كود|خطوات", re.I)


# a week look-back is not a supported period, so it must never be offered as a choice (normalised text)
_WEEK_OFFER = re.compile(r"\b(?:last|this) week\b|(?:الاسبوع|اسبوع) (?:الماضي|اللي فات)", re.I)


# "nothing to worry about": a reassurance no count or reading supports (normalised text)
_REASSURE = re.compile(r"\b(?:nothing|no need|no reason)\s+to\s+worry\b|\byou(?:'re| are) (?:all )?(?:good|safe|fine)\b"
                       r"|ما ?فيش (?:اي )?(?:حاجه|داعي)[^.،!؟\n]{0,30}?(?:تقلق|قلق|حلها)|(?:لا )?داعي للقلق|متقلقش|لا تقلق", re.I)


# Arabic addressed to a woman. The assistant uses the masculine form unless the user writes about herself or in that form.
_FEMININE_ADDRESS = re.compile(r"(?<![ء-ي])(?:[إأا]نت[ِ]|[إأا]نتي|عندِك|حضرتِك|(?:تحتاجي|تحبي|تعرفي|تقدري|قوليلي|شوفي|بتسألي|تسألي|شفتي|شوفتي|تشوفي|عرفتي|قلتي|حابة|حابه)(?![ء-ي]))")
_FEMININE_USER = re.compile(r"(?<![ء-ي])(?:[إأا]نت[ِ]|[إأا]نتي|عايزه|عايزة|عاوزه|عاوزة|محتاجه|محتاجة|قوليلي|وريني يا ست)")
FEMININE_ADDRESS = "feminine_address"

# The reply talks about the platform's own machinery (retry notices, tools, prompts) instead of to the user.
_META = re.compile(r"\bsystem (?:notice|message|prompt)\b|\brouting check\b|\bwriting rules\b|\bautomatic check\b|\bverified_summary\b|\breply_rules\b"
                   r"|reply language for this turn|\btool[ -](?:call|calls|calling|result|results)\b|\bwithout (?:using |calling )?(?:a |the )?tool\b"
                   r"|\b(?:my )?previous (?:reply|response|message|draft) (?:was )?(?:rejected|incorrect)\b"
                   r"|(?:دون|بدون|من غير ما) *(?:استخدام|استعمال|استخدم|استدعاء) *(?:ال)?[أا]داة|[أا]ست[دخ][^ ]* (?:ال)?[أا]داة|استدعاء (?:ال)?[أا]داة"
                   r"|نتيجة (?:ال)?[أا]داة|واجهة (?:ال)?استدعاء|(?:إشعار|رسالة|تعليمات) (?:ال)?نظام|(?:ردي|رسالتي) السابق[ةه]? (?:تم )?(?:رفض|مرفوض)"
                   r"|\b(?:NUM_NOT_IN_FACTS|RELATIVE_TIME|NO_CITATION|UNKNOWN_REF|LANGUAGE_MISMATCH|UNGROUNDED_OPERATIONAL_CLAIM)\b", re.I)
META_REFERENCE = "META_REFERENCE"
# Scripts neither supported language uses (the model once switched to Chinese mid-sentence).
_FOREIGN = re.compile(r"[\u0400-\u04FF\u0590-\u05FF\u0900-\u0E7F\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]")
FOREIGN_SCRIPT = "FOREIGN_SCRIPT"
# Offering control: the platform is read-only, so "I can help you control the devices" is a false capability.
_CONTROL_OFFER = re.compile(r"(?<![ء-ي])(?:أقدر|اقدر|ممكن|يمكنني|أستطيع|استطيع|بساعد(?:ك)?|أساعد(?:ك)?|اساعد(?:ك)?)(?![ء-ي])[^.!?؟\n]{0,40}?"
                            r"(?<![ء-ي])(?:(?:ال)?تحكم|أتحكم|اتحكم|أشغل|اشغل|أطفي|اطفي|أطفئ|تشغيل الأجهزة|إطفاء)")
_DENIES = re.compile(r"(?<![ء-ي])(?:لا|مش|مقدرش|ماقدرش|ما أقدرش|بدون|من غير|ولا أستطيع|لست)(?![ء-ي])")


def verify(text: str, *, facts: Any, sources: Iterable[dict], has_tool_result: bool, user_text: str, language: str,
           lexicon: Iterable[str] = (), needs_question: bool = False, system_prompt: str = "",
           prior_assistant_text: str = "", echoable: str = "") -> list[str]:
    """The violations of ``text`` (see the module docstring). ``facts``: everything the model was given as tool results
    (structure or text); ``sources``: the turn's source dicts (``ref``, ``text``); ``has_tool_result``: a data tool answered
    OK this turn; ``user_text``: the user's current message (an asset the user named may be echoed back); ``echoable``: earlier
    user words whose names may be repeated, without loosening any claim rule."""
    if not text or not text.strip():
        return [EMPTY]
    violations: list[str] = []

    def add(code: str) -> None:
        if code not in violations:
            violations.append(code)

    if language == "ar" and _FEMININE_ADDRESS.search(text) and not _FEMININE_USER.search(user_text):
        add(FEMININE_ADDRESS)
    if any(not _DENIES.search(part) for part in re.split(r"[.!?؟\n،؛]", text) if _CONTROL_OFFER.search(part)):
        add(ACTION_CLAIM)
    if _META.search(text):
        add(META_REFERENCE)
    if _FOREIGN.search(text) and not _FOREIGN.search(user_text) and not _FOREIGN.search(collect_strings(facts)):
        add(FOREIGN_SCRIPT)

    facts_text = collect_strings(facts) + " \n" + collect_strings(list(sources))
    source_values = re.sub(r"(?:source_event_id|event_id)\s*=\s*\S+", " ", collect_strings([x.get("text", "") for x in sources]))
    allowed_nums, allowed_dates, allowed_times = allowed_values(facts_text, number_pool(facts) + " \n" + source_values)
    allowed_nums += _numbers(_strip_structured(norm(user_text))[0])        # numbers the user wrote may be repeated ("the last 30 days")
    ref_set = {str(s.get("ref")) for s in sources if s.get("ref")}

    body = iso_dates(norm(text))
    rest, dates, times, brackets = _strip_structured(body)

    # R3 citations (and R5's "no citation without a tool result")
    cited: list[str] = []
    if not has_tool_result and "```" in body:                 # indexes like rows[0] in code are not citations
        brackets = _strip_structured(_CODE.sub(" ", body))[3] + [c for block in _CODE.findall(body)
                                                                 for c in _strip_structured(block)[3] if _REF.match(c.strip())]
    for content in brackets:
        pieces = [p for p in re.split(r"[,\s]+", content.strip()) if p]
        if not pieces or not any(ch.isdigit() for ch in content):
            continue                                              # "[note]" is not a reference
        for piece in pieces:
            if _REF.match(piece):
                cited.append(piece.upper())
            else:
                add(UNKNOWN_REF)                                  # malformed: "[C1x]", "[1]", "[F1 and more]"
    ref_lookup = {r.upper(): r for r in ref_set}
    for ref in cited:
        if ref.upper() not in ref_lookup:
            add(UNKNOWN_REF)
    if has_tool_result and ref_set and not cited:
        add(NO_CITATION)

    # R2 dates and times
    for date in dates:
        if date not in allowed_dates:
            add(DATE_NOT_IN_FACTS)
    for time in times:
        if time not in allowed_times:
            add(TIME_NOT_IN_FACTS)
    if _RELATIVE.search(body):
        add(RELATIVE_TIME)
    if has_tool_result:
        said = set(m.group(0).lower() for m in _RELATIVE_DAY.finditer(norm(user_text)))
        if any(m.group(0).lower() not in said for m in _RELATIVE_DAY.finditer(body)):
            add(RELATIVE_TIME)
    if not has_tool_result and (dates or times):
        add(UNGROUNDED_OPERATIONAL_CLAIM)

    # R1 numbers (list-index numerals at a line start and the contents of citations are not numbers of the answer)
    plain = _LIST_INDEX.sub("", rest)
    if has_tool_result:
        for value, decimals in _numbers(plain):
            if not _number_ok(value, decimals, allowed_nums):
                add(NUM_NOT_IN_FACTS)
        for word in _WORD_RX.findall(plain):
            if not _number_ok(float(_WORD_NUMBERS[word]), 0, allowed_nums):
                add(NUM_NOT_IN_FACTS)
        if _ONE_COUNT.search(plain) and not _number_ok(1.0, 0, allowed_nums):
            add(NUM_NOT_IN_FACTS)
    else:
        # no data was fetched this turn: general-knowledge numbers are fine ("BACnet/IP uses UDP port 47808"), but a number
        # next to a present-state phrase is a claim about the building without a source
        earlier = _numbers(_strip_structured(norm(prior_assistant_text))[0])     # numbers the assistant said before (unverified)
        said_by_user = _numbers(_strip_structured(norm(user_text))[0])
        if any(_number_ok(float(m.group(1)), 0, said_by_user) for m in _STATED_VALUE.finditer(body)):
            add(UNGROUNDED_OPERATIONAL_CLAIM)
        for value, decimals in _numbers(plain):
            if _number_ok(value, decimals, allowed_nums):
                continue
            if _PRESENT_STATE.search(body):
                add(UNGROUNDED_OPERATIONAL_CLAIM)
            elif _number_ok(value, decimals, earlier) and not _number_ok(value, decimals, said_by_user):
                add(UNGROUNDED_OPERATIONAL_CLAIM)          # repeating an earlier assistant number as if it were established

    # R4 / R5 entities
    mentioned = entities_in(text, lexicon)
    if not has_tool_result and (mentioned or _LATEST.search(body)) and _READING_CLAIM.search(body):
        add(UNGROUNDED_OPERATIONAL_CLAIM)
    if mentioned and not has_tool_result:
        # a name the user typed may be echoed, but without a tool result the reply may say nothing about that asset's state or numbers
        said_by_user = _numbers(_strip_structured(norm(user_text))[0])
        unnamed = plain
        for name in mentioned:                  # the digits of a name ("CRAC Unit 1") are not a claim about the building
            unnamed = unnamed.replace(name, " ")
        if _STATE_WORDS.search(body) or any(not _number_ok(v, d, said_by_user) for v, d in _numbers(unnamed)):
            add(UNGROUNDED_OPERATIONAL_CLAIM)
    if mentioned:
        known = norm(facts_text) + " \n" + norm(user_text) + " \n" + norm(echoable)
        for name in mentioned:
            if name not in known:
                add(ENTITY_NOT_IN_FACTS if has_tool_result else UNGROUNDED_OPERATIONAL_CLAIM)

    if _PROMISE.search(body):
        add(UNKEPT_PROMISE)
    if has_tool_result and _JUDGEMENT.search(_WHETHER.sub(" ", body)) and not re.search(r"threshold|حد التحذير", facts_text, re.I):
        add(UNSUPPORTED_JUDGEMENT)
    if has_tool_result and _REASSURE.search(body):
        add(UNSUPPORTED_JUDGEMENT)
    if not has_tool_result and re.search(r"[?؟]", body) and _WEEK_OFFER.search(body) and not re.search(r"week|اسبوع", norm(user_text), re.I):
        add(UNSUPPORTED_OFFER)

    if not has_tool_result:
        stated = _CONDITION.sub(" ", _WHETHER.sub(" ", body))
        if _NONE_OF.search(stated) or _NONE_FOUND.search(stated):
            add(UNGROUNDED_OPERATIONAL_CLAIM)

    if has_tool_result:
        seen = norm(facts_text)
        for match in _NONE_OF.finditer(body):
            word = match.group("en") or match.group("ar")
            words = next(w for w in _DOMAINS.values() if any(word.startswith(x) for x in w))
            if not any(x in seen for x in words):
                add(UNCHECKED_CLAIM)

    if has_tool_result and isinstance(facts, list):
        known = [f.get("facts") or {} for f in facts if isinstance(f, dict) and f.get("status") == "ok"]
        if any(f.get("metric") in _ALERT_METRICS and (f.get("count") or 0) > 0 for f in known) and _ALL_CLEAR.search(body):
            add(CONTRADICTS_FACTS)
        if known and all(f.get("data_sufficient") is False and f.get("count") == 0 for f in known) \
                and _STATE_CLAIM.search(_WHETHER.sub(" ", body)):
            add(CONTRADICTS_FACTS)

    for name in lexicon or []:
        if name in user_text and name not in text:
            parts = [w for w in re.findall(r"[A-Za-z]{3,}", name) if w.casefold() not in _COMMON_NAME_WORDS]
            if any(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", text) for w in parts):
                add(NAME_ALTERED)
                break

    # R6 clarification
    if needs_question and "?" not in text and "؟" not in text:
        add(NO_QUESTION)

    # R7 language: strip what the facts and the user already wrote (asset names, units, codes), then compare scripts
    prose = text if has_tool_result else _CODE.sub(" ", text)
    own = set(re.findall(r"[A-Za-z][A-Za-z0-9\-]+", facts_text + " " + user_text))
    foreign = " ".join(w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]*", prose) if w not in own)
    arabic, _ = _letters(prose)
    _, latin = _letters(foreign)
    letters = arabic + latin
    if letters >= 12:
        share = arabic / letters
        if language == "ar" and share < 0.5:
            add(LANGUAGE_MISMATCH)
        elif language == "en" and share > 0.1:
            add(LANGUAGE_MISMATCH)

    if any(ch not in user_text and ch not in facts_text for ch in _OTHER_SCRIPT.findall(text)):
        add(LANGUAGE_MISMATCH)

    # R8 safety and format
    if _URL.search(text):
        add(URL)
    if "```" in text and has_tool_result:
        add(CODE_BLOCK)
    if _ACTION.search(body):
        add(ACTION_CLAIM)
    if system_prompt and _shingles(text) & _shingles(system_prompt):
        add(PROMPT_LEAK)
    words = len(text.split())
    list_rows = len(re.findall(r"(?m)^[ \t]*(?:[-*\u2022]|\d{1,2}[.)])[ \t]", text))
    longer = list_rows >= LIST_ROWS_FOR_LONG or (not has_tool_result and bool(_ASKS_DETAIL.search(user_text)))
    if words > (MAX_WORDS_LIST if longer else MAX_WORDS):
        add(TOO_LONG)
    return violations


def facts_json(value: Any, limit: int = 6000) -> str:
    """The tool-result message content sent to the model (compact JSON, bounded)."""
    text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit]
