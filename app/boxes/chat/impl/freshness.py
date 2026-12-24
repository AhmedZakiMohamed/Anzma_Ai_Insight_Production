"""How old the data behind an answer is, judged against the CURRENT time, and the warning code appends. The model never
decides or words this. Limits: the deployment's global reporting expectations (interval x stale multiplier). With no
limit configured the answer says that freshness cannot be judged; none is assumed."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

def now() -> datetime:
    return datetime.now(timezone.utc)


def parse(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def limit_s(info: dict, kind: str) -> int | None:
    return info.get(f"{kind}_stale_s") or None


def _unjudged(at: datetime, lang: str) -> str:
    return (f"Warning: no freshness limit is configured, so I cannot judge whether this is current. The latest record is from {_shown(at)}."
            if lang == "en" else
            f"تنبيه: لا يوجد حد مهيأ لحداثة البيانات، لذلك لا أستطيع الحكم إن كانت حالية. آخر سجل بتاريخ {_shown(at)}.")


def age_text(seconds: float, lang: str) -> str:
    if seconds >= 172800:
        return f"{int(seconds // 86400)} days" if lang == "en" else f"{int(seconds // 86400)} يوم"
    if seconds >= 7200:
        return f"{int(seconds // 3600)} hours" if lang == "en" else f"{int(seconds // 3600)} ساعة"
    return f"{int(seconds // 60)} minutes" if lang == "en" else f"{int(seconds // 60)} دقيقة"


def _shown(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def record_note(ts: Any, kind: str, lang: str, info: dict | None = None) -> str | None:
    """The warning for one reading or status, or None when it is recent enough (or the reads cannot say: ``info`` None)."""
    if not isinstance(info, dict):
        return None
    at = parse(ts)
    if at is None:
        return ("Warning: the time of this data is unknown, so it cannot be treated as current." if lang == "en"
                else "تنبيه: وقت هذه البيانات غير معروف، لذلك لا يمكن اعتبارها حالية.")
    limit = limit_s(info, kind)
    if limit is None:
        return _unjudged(at, lang)
    age = (now() - at).total_seconds()
    if age <= limit:
        return None
    return (f"Warning: this data is old. The latest record is from {_shown(at)} ({age_text(age, lang)} ago), so it does not show the present state."
            if lang == "en" else
            f"تنبيه: هذه البيانات قديمة. آخر سجل بتاريخ {_shown(at)} (منذ {age_text(age, lang)})، لذلك لا يعبر عن الحالة الحالية.")


def feed_note(info: dict | None, lang: str, systems=None) -> str | None:
    """The warning for counts and lists: is data still arriving from the systems in scope? None when it is, or when the
    reads cannot say (``info`` None). "No recent events" is never presented as "all is well"."""
    if not isinstance(info, dict):
        return None
    latest = {code: parse(ts) for code, ts in (info.get("latest_by_system") or {}).items()
              if systems is None or code in systems}
    latest = {code: ts for code, ts in latest.items() if ts is not None}
    if not latest:
        return ("Warning: no source data is stored for this scope, so I cannot say anything about the current state." if lang == "en"
                else "تنبيه: لا توجد بيانات مصدر مخزنة لهذا النطاق، لذلك لا أستطيع قول أي شيء عن الحالة الحالية.")
    newest = max(latest.values())
    limit = limit_s(info, "event")
    if limit is None:
        return _unjudged(newest, lang)
    age = (now() - newest).total_seconds()
    if age > limit:
        return (f"Warning: no new source data since {_shown(newest)} ({age_text(age, lang)} ago). A zero or short result here does not "
                "mean nothing happened or that the systems are healthy." if lang == "en" else
                f"تنبيه: لم تصل بيانات جديدة من المصادر منذ {_shown(newest)} (منذ {age_text(age, lang)}). النتيجة الصفرية أو القليلة هنا "
                "لا تعني أنه لم يحدث شيء أو أن الأنظمة سليمة.")
    old = sorted((code, ts) for code, ts in latest.items() if (now() - ts).total_seconds() > limit)
    if not old:
        return None
    names = ", ".join(f"{code} ({_shown(ts)})" for code, ts in old)
    return (f"Warning: no recent data from {names}, so this result may be incomplete for those systems." if lang == "en"
            else f"تنبيه: لا توجد بيانات حديثة من {names}، لذلك قد تكون النتيجة ناقصة لهذه الأنظمة.")
