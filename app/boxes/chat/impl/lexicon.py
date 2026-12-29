"""Vocabulary and text normalisation for the conversation guards (Chat box, private).

The guards decide whether a tool argument is something the USER said (principle P3 of the conversational-assistant spec):
a period, a severity, an asset or zone name. They only read user-authored text; the model's own guess never counts.
All patterns run on ``norm()`` text: lower case, Arabic-Indic digits mapped to ASCII, tashkeel and tatweel removed, alef
variants and ya/ta-marbuta folded, so one pattern covers the common Arabic spellings.
"""
from __future__ import annotations

import re

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TASHKEEL = re.compile("[\u064b-\u065f\u0670\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def norm(text: str) -> str:
    """Matching form of a text (never shown to the user)."""
    return _TASHKEEL.sub("", str(text or "").translate(_DIGITS)).translate(_FOLD).lower()


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# ---------------------------------------------------------------------------------------------------------- periods
# the supported relative periods of tool_router.PERIODS, in English and Arabic (normalised spelling)
PERIOD_PATTERNS: dict[str, re.Pattern] = {
    "today": _rx(r"\btoday\b|\bthis (?:very )?day\b|(?<![ء-ي])(?:اليوم|النهارده|انهارده)(?![ء-ي])"),
    "yesterday": _rx(r"\byesterday\b|(?<![ء-ي])(?:امس|امبارح)(?![ء-ي])|البارحه|البارحة"),
    "last_7_days": _rx(r"\b(?:last|past|previous)\s+(?:7|seven)\s+days\b|(?:اخر|خلال|ال)\s*(?:7|سبعه)\s*ايام|الايام السبعه الماضيه"),
    "last_30_days": _rx(r"\b(?:last|past|previous)\s+(?:30|thirty)\s+days\b|(?:اخر|خلال)\s*(?:30|ثلاثين)\s*(?:يوم|يوما)"),
    "this_month": _rx(r"\bthis month\b|\bcurrent month\b|هذا الشهر|الشهر الحالي|الشهر الجاري"),
    "last_month": _rx(r"\blast month\b|\bprevious month\b|\bpast month\b|الشهر الماضي|الشهر السابق"),
}
# periods people ask for that Chat does not support: ask, offer the supported ones, never approximate
_MONTHS_EN = "january|february|march|april|may|june|july|august|september|october|november|december"
_MONTHS_AR = "يناير|فبراير|مارس|ابريل|مايو|يونيو|يوليو|اغسطس|سبتمبر|اكتوبر|نوفمبر|ديسمبر|كانون|شباط|اذار|نيسان|ايار|حزيران|تموز|ايلول|تشرين"
UNSUPPORTED_PERIOD = _rx(r"\b(?:this|last|past|previous|next)\s+week\b|\bweek(?:end)?s?\b|\b(?:" + _MONTHS_EN + r")\b"
                         r"|(?<![ء-ي])(?:الاسبوع|اسبوع)(?![ء-ي])|هذا الاسبوع|(?<![ء-ي])(?:" + _MONTHS_AR + r")(?![ء-ي])")


def periods_in(text: str) -> list[str]:
    """The supported relative periods the text mentions (document order not needed; each at most once)."""
    t = norm(text)
    return [name for name, rx in PERIOD_PATTERNS.items() if rx.search(t)]


def unsupported_period(text: str) -> bool:
    t = norm(text)
    found = UNSUPPORTED_PERIOD.search(t)
    if found is None:
        return False
    if found.group(0) == "may":      # the verb "may": only a month when written as "May 3"/"in May"
        return bool(re.search(r"\b(?:in|during|of)\s+May\b|\bMay\s+\d", str(text)))
    return True


# ------------------------------------------------------------------------------------------------ alert filter words
SEVERITY_WORDS = {
    "critical": _rx(r"\bcritical\b|حرج|حرجه|خطير"),
    "warning": _rx(r"\bwarning|\bwarn\b|تحذير"),
    "info": _rx(r"\binfo\b|\binformational\b|\binformation\b|معلومات|معلوماتي"),
}
OPEN_WORDS = _rx(r"\bopen\b|\bunresolved\b|\bactive\b|مفتوح|غير محلول|نشط")
_NUMBER_WORDS = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty|twenty-four|واحد|اثنين|اثنتين|ثلاث\w*|اربع\w*|خمس\w*|ست\w*|سبع\w*|ثماني\w*|تسع\w*|عشر\w*)"
WINDOW_WORDS = _rx(r"\b" + _NUMBER_WORDS + r"\s*(?:hours?|hrs?|days?)\b|\b(?:last|past)\s+(?:hour|day|24)\b|\btoday\b|\byesterday\b"
                   r"|" + _NUMBER_WORDS + r"\s*(?:ساعه|ساعات|يوم|ايام|يوما)|(?<![ء-ي])(?:اليوم|النهارده|انهارده|امس|امبارح)(?![ء-ي])|(?:اخر|خلال)\s*ساعه")


def severity_in(text: str, severity: str) -> bool:
    rx = SEVERITY_WORDS.get(severity)
    return bool(rx and rx.search(norm(text)))


def open_in(text: str) -> bool:
    return bool(OPEN_WORDS.search(norm(text)))


def window_in(text: str) -> bool:
    return bool(WINDOW_WORDS.search(norm(text)))


# ------------------------------------------------------------------------------------------------------- tool words
METRIC_WORDS = {
    "temperature": _rx(r"\btemperature\b|\btemp\b|\bdegrees?\b|\bhot\b|\bcold\b|حرار|درجه"),
    "humidity": _rx(r"\bhumidity\b|\bhumid\b|رطوب"),
}
SYSTEM_WORDS = {
    "HVAC": _rx(r"\bhvac\b|\bair.?condition\w*|تكييف|مكيف"),
    "ACCESS_CONTROL": _rx(r"\baccess.?control\b|\bdoors?\b|ابواب|(?<![ء-ي])(?:ال)?باب(?![ء-ي])|التحكم في الدخول|اكسس كنترول"),
    "FIRE_ALARM": _rx(r"\bfire\b|\bsmoke\b|حريق|دخان"),
    "CCTV": _rx(r"\bcctv\b|\bcameras?\b|كاميرا|كاميرات"),
    "NETWORKING": _rx(r"\bnetwork\w*\b|\bswitch(?:es)?\b|\brouters?\b|شبك|سويتش"),
}


# "open a ticket for ...": asks for a request form (norm() text). It is not a control request, although "open" is a control verb.
TICKET_REQUEST = _rx(r"\b(?:(?:create|raise|file|log|submit|prepare)\s+(?:me\s+|us\s+)?(?:(?:an?|new|request|maintenance|service)\s+){0,4}"
                     r"|(?:open|make|start|add|need|want)\s+(?:me\s+|us\s+)?(?:(?:an?|new|request|maintenance|service)\s+){1,4})(?:ticket|request)\b"
                     r"|(?<![ء-ي])و?(?:افتح|نفتح|تفتح|فتح|اعمل|نعمل|تعمل|عمل|انشي|تنشي|انشاء|سجل|تسجل|جهز|تجهز|قدم|ارفع|ترفع|محتاج|عايز|عاوز|اريد)(?:لي|لنا)?\s+"
                     r"(?:لي\s+|لنا\s+)?(?:تذكره|تيكت|تكت|طلب|بلاغ)(?![ء-ي])")


def metric_in(text: str, metric: str) -> bool:
    rx = METRIC_WORDS.get(metric)
    return bool(rx and rx.search(norm(text)))


def system_in(text: str, system: str) -> bool:
    rx = SYSTEM_WORDS.get(system)
    return bool(rx and rx.search(norm(text)))


# ------------------------------------------------------------------------------------------------- asset/zone names
# Arabic (and short English) ways of naming the assets and zones the platform's demo/reference data uses. A target the model
# sends in English is accepted when the user wrote its English name OR one of these aliases. Deployments with other names get
# the plain rule (the name must appear in the user's text) until an alias registry exists (Phase 2).
TARGET_ALIASES: dict[str, tuple[str, ...]] = {
    "server room": ("اوضه السيرفر", "السيرفر روم", "غرفه السيرفر", "غرفه الخادم", "غرفه الخوادم", "غرفه السيرفرات", "غرفه الخوادم"),
    "lobby": ("اللوبي", "لوبي", "الردهه", "البهو"),
    "control room": ("غرفه التحكم",),
    "cold aisle a": ("الممر البارد",),
    "roof plant": ("غرفه المعدات", "محطه السطح", "السطح"),
    "crac unit 1": ("وحده التكييف", "كراك"),
    "air handler 1": ("وحده معالجه الهواء", "وحده مناوله الهواء"),
}


# "the room" names no room: a bare generic word must not select whichever stored name happens to contain it (normalised text)
_GENERIC_PLACE = _rx(r"(?:(?:the|this|that|a|my|our) )?(?:room|zone|area|place|unit|sensor|device|asset|building|floor)"
                     r"|(?:ال)?(?:غرفه|منطقه|مكان|اوضه|وحده|حساس|جهاز|مبني|طابق)(?: (?:دي|ده))?")


def target_in(text: str, target: str) -> bool:
    """True when ``target`` (a name the model chose) is something the user wrote: the name itself, or a known alias."""
    t, wanted = norm(text), norm(target).strip()
    if not wanted or _GENERIC_PLACE.fullmatch(wanted):
        return False
    if wanted in t:
        return True
    for key, aliases in TARGET_ALIASES.items():
        if (wanted == key or wanted in key or key in wanted) and any(alias in t for alias in aliases):
            return True
    return False
