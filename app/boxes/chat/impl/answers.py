"""
The Chat box logic (moved from app/api/chat_lite.py in step 16; the HTTP edge stays there): question -> typed tool
routing -> grounded answer, for POST /chat and GET /chat/questions.

  * doors after hours / devices offline -> typed analytics tools (model picks the tool if available, else deterministic)
  * alert records (count or list), the dashboard's "Critical events" / "Alerts raised" event KPIs, open incidents, offline
    cameras, temperature / humidity, CRAC temperature vs its configured threshold, playbook suggestions for the last alert ->
    the Analytics box's ``chat_reads()`` (O2), which calls the DB box's SHARED operational reads, the same functions the
    Dashboard and the Alerts API use, inside one building/system scope (step 3; no SQL here, no model-written SQL anywhere)
  * anything else -> OUT_OF_SCOPE (source RULES), which lists what chat can answer
The response uses the field names chat-widget.js reads (answer, language, source, grounding, sources, ...).
"""
import logging
import re
from datetime import timedelta

from app.boxes.chat.errors import ChatInvalid, ChatScopeRequired, ChatUnavailable
from app.boxes.chat.impl import access, discovery_tool, freshness, tool_router
from dataclasses import dataclass

from app.boxes.config.api import ALERT_THRESHOLDS
from app.boxes.model.api import ModelError, load_prompt, model_options

log = logging.getLogger("anzma.chat")

try:
    # Known Chat -> Alerts violation (doc 4, O2): playbook suggestions and their plain fact labels are Alerts code
    from app.boxes.alerts.api import recommendations as recs
    from app.boxes.alerts.api import alert_config as alert_cfg
except Exception:  # pragma: no cover - fallback if a submodule is unavailable in a minimal env
    import traceback
    traceback.print_exc()          # never hide a failed import: it silently disables the grounded HVAC answer
    recs = None
    alert_cfg = None

def _grounding_compute(success: bool, *, rows=None, allow_empty=True):
    if not success:
        return False
    if rows is None:
        return True
    if isinstance(rows, list):
        return True if allow_empty or rows else False
    return bool(rows)


# The first universal-platform slice uses only these typed operational tools: model output selects a
# calculation and parameters, while the analytics service remains authoritative.
TOOL_ROUTER_PROMPT = load_prompt("chat_tool_router", 1)   # app/boxes/model/prompts/chat_tool_router.v1.txt
OPERATIONAL_ANALYTICS_TOOLS = [
    {
        "name": "analyze_after_hours_doors",
        "description": "Count explicit physical door-open events after the user-stated local time, or 20:00 by default.",
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
            "end_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
            "building_code": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    },
    {
        "name": "rank_offline_devices",
        "description": "Rank devices by explicit offline incidents in a date range.",
        "parameters": {"type": "object", "properties": {
            "start_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
            "end_date": {"type": "string", "description": "Inclusive ISO date YYYY-MM-DD"},
            "building_code": {"type": "string"},
        }, "required": ["start_date", "end_date"]},
    },
]


def _humidity_question(reads, body, lang, msg_low):
    if "humidity" not in msg_low and "رطوبة" not in msg_low:
        return None
    return _metric_question(reads, body, lang, msg_low)


def _camera_question(reads, body, lang, msg_low):
    if _ALERT_WORD.search(msg_low):
        return None      # "alerts for camera 02" asks about alert records, which stay open after the camera recovers
    if "camera" not in msg_low and "كاميرا" not in msg_low and "offline" not in msg_low and "غير متصلة" not in msg_low and "لا تعمل" not in msg_low:
        return None
    return _camera_core(reads, lang)


def _camera_core(reads, lang):
    if not reads.system_allowed("CCTV"):
        return _out_of_scope(lang)      # a scope without CCTV never sees camera state (and is not told "no events")
    info = reads.data_freshness()
    status = reads.camera_status()      # the Dashboard's fault-state rule, in the session scope (db box, shared)
    as_of, rows, unknown = status["as_of"], status["offline"], status["unknown"]
    if as_of is None:
        if unknown:
            names = ", ".join(unknown[:5])
            answer = (f"No camera status events are stored for {len(unknown)} camera(s) ({names}), so I cannot tell whether they are offline."
                      if lang == "en" else f"لا توجد أحداث مخزنة لحالة {len(unknown)} من الكاميرات ({names})، لذلك لا أستطيع تحديد ما إذا كانت غير متصلة.")
        else:
            answer = ("No camera status events are stored, so I cannot tell which cameras are offline." if lang == "en"
                      else "لا توجد أحداث مخزنة لحالة الكاميرات، لذلك لا أستطيع تحديد الكاميرات غير المتصلة.")
        return _noted(_reply(answer, lang, "DATABASE", False, sources=[{"ref": "Q1", "text": "Camera status events — none stored"}],
                             sufficient=False, extra={"count": 0, "session_state": {"last_assets": []}}), freshness.feed_note(info, lang, ("CCTV",)))
    passed = _grounding_compute(True, rows=rows)
    total = len(rows)
    names = ", ".join(r["asset_name"] for r in rows[:5])
    when = (f" as of {as_of} (latest camera status event)" if lang == "en" else f" حتى {as_of} (آخر حدث لحالة الكاميرات)")
    if lang == "en":
        answer = (f"There are no offline cameras{when}." if total == 0 else
                  f"There is 1 offline camera{when}: {names}." if total == 1 else
                  f"There are {total} offline cameras{when}: {names}.")
        if unknown:
            answer += f" {len(unknown)} camera(s) have no status event, so their state is unknown: {', '.join(unknown[:5])}."
    else:
        answer = (f"لا توجد كاميرات غير متصلة{when}." if total == 0 else
                  f"توجد كاميرا واحدة غير متصلة{when}: {names}." if total == 1 else
                  f"يوجد {total} من الكاميرات غير المتصلة{when}: {names}.")
        if unknown:
            answer += f" {len(unknown)} من الكاميرات بلا أي حدث حالة، لذلك حالتها غير معروفة: {', '.join(unknown[:5])}."
    sources = [{"ref": "Q1", "text": f"Camera status events up to {as_of} — {total} offline camera{'' if total == 1 else 's'}"
                                     + (f"; {len(unknown)} with unknown state" if unknown else "")}]
    return _noted(_reply(answer, lang, "DATABASE", passed, sources, sufficient=not unknown,
                         extra={"count": total, "session_state": {"last_assets": [r["asset_name"] for r in rows]}}),
                  freshness.record_note(as_of, "event", lang, info))


def _metric_question(reads, body, lang, msg_low):
    metric = None
    if "humidity" in msg_low or "رطوبة" in msg_low:
        metric = "humidity"
    elif "temperature" in msg_low or "حرارة" in msg_low or "temp" in msg_low:
        metric = "temperature"
    if metric is None:
        return None
    target = None
    for needle in ["crac unit 1", "air handler 1", "server room", "cold aisle a", "control room", "lobby", "roof plant"]:
        if needle in msg_low:
            target = needle
            break
    if target is None:
        target = "crac unit 1" if "crac" in msg_low else ""
    return _metric_core(reads, lang, metric, target)


_METRIC_AR = {"temperature": "لدرجة الحرارة", "humidity": "للرطوبة"}


_CELSIUS = {"c", "°c", "degc"}


def _with_unit(number: str, unit) -> str:
    """The number with the unit stored for its metric ("23.40 °C"). No stored unit, no unit: one is never assumed."""
    unit = str(unit or "").strip()
    if not unit:
        return number
    if unit.lower() in _CELSIUS:
        unit = "°C"
    return number + ("" if unit == "%" else " ") + unit


def _metric_core(reads, lang, metric, target):
    info = reads.data_freshness()
    row, status = reads.metric_latest(metric, target)
    if status == "no_target":      # no asset or zone named: ask, instead of reading a row that does not exist
        answer = ("Which asset or zone do you mean? Name it, for example \"Server Room\" or \"CRAC Unit 1\"." if lang == "en"
                  else "أي أصل أو منطقة تقصد؟ اذكره، مثل \"Server Room\" أو \"CRAC Unit 1\".")
        return _reply(answer, lang, "DATABASE", False, sufficient=False, extra={"count": 0, "metric": metric, "target": target})
    if status == "no_data":
        label = "humidity" if metric == "humidity" else "temperature"
        answer = f"There is no {label} data for that asset or zone in the database." if lang == "en" else f"لا توجد قراءات {_METRIC_AR[label]} لهذا الأصل أو المنطقة في قاعدة البيانات."
        return _reply(answer, lang, "DATABASE", True, sources=[{"ref": "Q1", "text": f"{metric.capitalize()} readings for that asset or zone — no readings"}],
                      sufficient=False, extra={"count": 0, "metric": metric, "target": target})
    timestamp = row["ts"]
    value = float(row["value"])
    label = "humidity" if metric == "humidity" else "temperature"
    shown = _with_unit(f"{value:.2f}", row.get("unit"))
    answer = (
        f"The latest {label} reading for {row['asset_name']} is {shown} at {timestamp}." if lang == "en" else f"آخر قراءة {_METRIC_AR[label]} في {row['asset_name']}: {shown}، بتاريخ {timestamp}."
    )
    passed = _grounding_compute(True, rows=[row])
    return _noted(_reply(answer, lang, "DATABASE", passed, [{"ref": "Q1", "text": f"{metric.capitalize()} readings for {row['asset_name']} — latest {shown} at {timestamp}"}], extra={"count": 1, "metric": metric, "value": value, "ts": str(timestamp), "asset_name": row["asset_name"]}),
                  freshness.record_note(timestamp, "telemetry", lang, info))


_ALERT_WORD = re.compile(r"(?:alert|alerts|تنبيه|تنبيهات|إنذار|إنذارات|ال(?:ا?)رت|ال(?:ا?)لت|ال(?:ا?)لرت)")
_ALERT_NOUNS_AR = ("تنبيه", "إنذار", "الرت", "الالت")
_LIST_WORDS = ("show", "list", "which", "what are", "what alerts", "latest", "recent", "details", "اعرض", "عرض", "قائمة",
               "ما هي", "ما هى", "أي ", "اي ")
_COUNT_WORDS = ("how many", "count", "number of", "total", "عدد", "كم", "إجمالي", "المجموع")
# Event KPIs are asked in a window; when the question gives none, this is the Dashboard's default (and it is said in the answer).
DEFAULT_EVENT_HOURS = 24


def _alert_intent(message):
    """The alert question as data: which of the three metrics, which filters. Alert RECORDS (the ``alerts`` table),
    ``critical_alerts`` ("Critical events") and ``alerts_raised`` (the Dashboard KPIs over event_records) are different numbers."""
    low = message.lower()
    has_alert = bool(_ALERT_WORD.search(low))
    ar_alert = any(noun in low for noun in _ALERT_NOUNS_AR)
    severity = None
    if has_alert and (("critical" in low and "alert" in low) or ("حرج" in low and ar_alert)):
        severity = "critical"
    elif has_alert and (("warning" in low and "alert" in low) or ("تحذير" in low and ar_alert)):
        severity = "warning"
    elif has_alert and (("info" in low and "alert" in low) or ("معل" in low and ar_alert)):
        severity = "info"
    open_only = has_alert and (("open" in low and "alert" in low) or ("مفتوح" in low and ar_alert))
    wants_list = any(word in low for word in _LIST_WORDS) and not any(word in low for word in _COUNT_WORDS)
    raised = "raised" in low or "alerts raised" in low
    return severity, open_only, wants_list, raised


def _alert_count_answer(reads, body, lang, message):
    severity, open_only, wants_list, raised = _alert_intent(message)
    hours = body.hours
    if wants_list:
        return _alert_list(reads, lang, severity, open_only, hours)
    if raised or (severity == "critical" and not open_only):
        # the Dashboard's tiles ("Alerts raised", "Critical events"): events in a window, computed by the shared read
        return _alert_event_core(reads, lang, "alerts_raised" if raised and severity != "critical" else "critical_alerts",
                                 hours)
    return _alert_count_core(reads, lang, severity, open_only, hours)


def _with_filter_note(reply, lang, low):
    """The alert reads cannot narrow to one asset or system: say so when the question named one."""
    if not any(word in low for word in _SYSTEM_WORDS):
        return reply
    note = ("Note: this covers all assets and systems in scope; I cannot filter by one asset or system." if lang == "en"
            else "ملاحظة: يشمل هذا كل الأصول والأنظمة ضمن النطاق؛ لا أستطيع التصفية حسب أصل أو نظام واحد.")
    return {**reply, "answer": f"{reply['answer']}\n\n{note}"}


def _window_text(lang, hours, window):
    if window is None or window is False:
        return ""
    start, end = (t.strftime("%Y-%m-%d %H:%M UTC") if hasattr(t, "strftime") else str(t) for t in window)
    return (f" (the last {hours} h, from {start} to {end})" if lang == "en"
            else f" (آخر {hours} ساعة، من {start} إلى {end})")


def _alert_event_core(reads, lang, kpi, hours):
    """Dashboard KPI ``critical_alerts`` / ``alerts_raised`` (event_records), same service, same window anchor."""
    asked = hours if hours is not None else DEFAULT_EVENT_HOURS
    info = reads.data_freshness()
    counts = reads.alert_event_counts(asked)
    if counts is None:
        text = ("There is no stored data, so I cannot count alert events." if lang == "en"
                else "لا توجد بيانات مخزنة، لذلك لا أستطيع عد أحداث التنبيهات.")
        return _reply(text, lang, "DATABASE", False, sufficient=False,
                      sources=[{"ref": "Q1", "text": "Alert events — no stored data"}], extra={"count": 0})
    count = counts[kpi]
    window = (counts["start"], counts["end"])
    label_en = "critical event" if kpi == "critical_alerts" else "alert event (warning or critical)"
    label_ar = "حدث حرج" if kpi == "critical_alerts" else "حدث تنبيه (تحذير أو حرج)"
    tile = "Critical events" if kpi == "critical_alerts" else "Alerts raised"
    note_en = f"The dashboard's \"{tile}\" tile counts back from the newest stored record, so it can differ from this figure."
    note_ar = f"بطاقة \"{tile}\" في لوحة المتابعة تحسب من أحدث سجل مخزن، لذلك قد تختلف عن هذا الرقم."
    default_note = "" if hours is not None else (f" No period was given, so the last {asked} hours were used."
                                                 if lang == "en" else f" لم تُحدَّد فترة، لذا استُخدمت آخر {asked} ساعة.")
    if lang == "ar":
        answer = f"عدد {label_ar}: {count}{_window_text(lang, asked, window)}. {note_ar}{default_note}"
    else:
        answer = (f"There is 1 {label_en}" if count == 1 else f"There are {count} {label_en}s") + \
            f"{_window_text(lang, asked, window)}. {note_en}{default_note}"
    passed = _grounding_compute(True, rows=[{"n": count}])
    sources = [{"ref": "Q1", "text": f"Alert events ({'critical-severity' if kpi == 'critical_alerts' else 'warning and critical'}, "
                                     f"{window[0]} to {window[1]}) — {count}"}]
    return _noted(_reply(answer, lang, "DATABASE", passed, sources, hours=asked,
                         extra={"count": count, "metric": kpi, "severity": "critical" if kpi == "critical_alerts" else None,
                                "open_only": False, "session_state": {"last_assets": []}}), freshness.feed_note(info, lang))


def _alert_filters(severity, open_only):
    return severity, (["open", "acknowledged"] if open_only else None)


def _alert_count_core(reads, lang, severity, open_only, hours):
    """Alert RECORDS (rows of the ``alerts`` table, what the Alerts list shows), in the Dashboard window when ``hours``."""
    sev, statuses = _alert_filters(severity, open_only)
    info = reads.data_freshness()
    count, _, window = reads.alert_records(severity=sev, statuses=statuses, hours=hours)
    if window is False:
        text = ("There is no stored data, so I cannot count alert records in a time window." if lang == "en"
                else "لا توجد بيانات مخزنة، لذلك لا أستطيع عد سجلات التنبيهات ضمن نافذة زمنية.")
        return _reply(text, lang, "DATABASE", False, sufficient=False,
                      sources=[{"ref": "Q1", "text": "Alert records — no stored data"}], extra={"count": 0})
    wtxt = _window_text(lang, hours, window)
    if lang == "ar":
        label = "سجلات تنبيهات مفتوحة" if open_only else {"warning": "سجلات تنبيهات تحذيرية",
                                                         "info": "سجلات تنبيهات معلومات",
                                                         "critical": "سجلات تنبيهات حرجة"}.get(severity, "سجلات تنبيهات")
        window_s = f" خلال آخر {hours} ساعة{wtxt}." if hours is not None else " في كل السجلات المخزنة."
        answer = f"هناك {count} من {label}{window_s} {ALERT_COUNT_NOTE['ar']}"
    else:
        label = "open alert record" if open_only else {"warning": "warning alert record", "info": "info alert record",
                                                        "critical": "critical alert record"}.get(severity, "alert record")
        window_s = f" in the last {hours} hours{wtxt}." if hours is not None else " in the database (all time)."
        answer = (f"There is 1 {label}" if count == 1 else f"There are {count} {label}s") + f"{window_s} {ALERT_COUNT_NOTE['en']}"
    checked = [severity] if severity else []
    checked += ["open"] if open_only else []
    checked += [f"last {hours} hours" if hours is not None else "all time"]
    passed = _grounding_compute(True, rows=[{"n": count}])
    sources = [{"ref": "Q1", "text": "Alert records" + (f" ({', '.join(checked)})" if checked else "")
                                     + f" — {count} match{'' if count == 1 else 'es'}; not the dashboard's event-based alert tiles"}]
    return _noted(_reply(answer, lang, "DATABASE", passed, sources, hours=hours,
                         extra={"count": count, "metric": "alert_records", "severity": severity, "open_only": open_only,
                                "session_state": {"last_assets": []}}), freshness.feed_note(info, lang))


_SEVERITY_AR = {"critical": "حرج", "warning": "تحذيري", "info": "معلوماتي"}
_STATUS_AR = {"open": "مفتوح", "acknowledged": "تم الإقرار", "resolved": "تم الحل", "closed": "مغلق"}


def _severity_status(lang, severity, status=None):
    """"CRITICAL (open)" for a list line; in Arabic the two words only (names on the same line are never translated)."""
    if lang == "ar":
        word = _SEVERITY_AR.get(str(severity), str(severity))
        return word if status is None else f"{word} ({_STATUS_AR.get(str(status), status)})"
    return str(severity).upper() if status is None else f"{str(severity).upper()} ({status})"


def _alert_list(reads, lang, severity, open_only, hours, limit=5):
    """The actual alert records (newest first) with their details, from the Alerts read service's filter."""
    sev, statuses = _alert_filters(severity, open_only)
    info = reads.data_freshness()
    total, rows, window = reads.alert_records(severity=sev, statuses=statuses, hours=hours, limit=limit)
    if window is False:
        return _alert_count_core(reads, lang, severity, open_only, hours)
    if not rows:
        text = ("No alert records match that request." if lang == "en" else "لا توجد سجلات تنبيهات مطابقة لهذا الطلب.")
        return _noted(_reply(text, lang, "DATABASE", _grounding_compute(True, rows=[]),
                             sources=[{"ref": "Q1", "text": "Alert records — 0 match"}], hours=hours,
                             extra={"count": 0, "metric": "alert_records", "session_state": {"last_assets": []}}), freshness.feed_note(info, lang))
    shown = f" (showing {len(rows)} of {total})" if total > len(rows) else ""
    shown_ar = f" (عرض {len(rows)} من {total})" if total > len(rows) else ""
    lines = [f"Alert records, newest first{shown}:" if lang == "en" else f"سجلات التنبيهات، الأحدث أولاً{shown_ar}:"]
    sources = []
    for idx, row in enumerate(rows, 1):
        ref = f"F{idx}"
        lines.append(f"- [{ref}] {_severity_status(lang, row['severity'], row['status'])}: {row['title']} — {row['asset_name']}, {row['zone']}")
        sources.append({"ref": ref, "text": f"Alert {row['id']} — {row['severity']} {row['status']}, "
                                            f"{row['asset_name']} ({row['system']}, {row['zone']}), {row['first_ts']} to {row['last_ts']}"
                                            + (f"; incident {row['incident_id']}" if row.get("incident_id") else "")})
    return _noted(_reply("\n".join(lines), lang, "DATABASE", _grounding_compute(True, rows=rows), sources, hours=hours,
                         extra={"count": total, "metric": "alert_records", "severity": severity, "open_only": open_only,
                                "session_state": {"last_alert_id": rows[0]["id"], "last_assets": []}}), freshness.feed_note(info, lang))


def _incident_list(reads, body, lang):
    """Open incidents: the Dashboard "Open incidents" value and its rows, one scope predicate (db box, shared)."""
    info = reads.data_freshness()
    rows = reads.open_incidents()
    total = reads.open_incident_count()
    passed = _grounding_compute(True, rows=rows)
    if not rows:
        text = "There are no open incidents in the database." if lang == "en" else "لا توجد حوادث مفتوحة في قاعدة البيانات."
        return _noted(_reply(text, lang, "FALLBACK", passed, sources=[{"ref": "F1", "text": "Incident records — 0 open incidents"}],
                             extra={"count": total}), freshness.feed_note(info, lang))

    shown = ""
    if total > len(rows):
        shown = f" (showing {len(rows)} of {total})" if lang == "en" else f" (عرض {len(rows)} من {total})"
    lines = [f"Open incidents, most severe first{shown}:" if lang == "en" else f"الحوادث المفتوحة، الأكثر خطورة أولاً{shown}:"]
    sources = []
    for idx, row in enumerate(rows, 1):
        alert_ids = row["alert_ids"] or []
        fact_ref = f"F{idx}"
        lines.append(f"- [{fact_ref}] {_severity_status(lang, row['severity'])}: {row['title']}")
        linked = ", ".join(str(a) for a in alert_ids) or "none"
        sources.append({"ref": fact_ref, "text": f"Incident {row['incident_id']} — {row['status']} from {row['first_ts']} to {row['last_ts']}; linked alerts: {linked}"})
    return _noted(_reply("\n".join(lines), lang, "FALLBACK", passed, sources,
                         extra={"count": total, "session_state": {"last_incident_id": rows[0]["incident_id"]}}), freshness.feed_note(info, lang))


def _hvac_temp_higher_fallback(reads, body, lang):
    info = reads.data_freshness()
    temp_rows = reads.crac_latest_temperature()
    if not temp_rows:
        return _reply(
            "I could not find temperature readings for a CRAC asset, so I cannot verify whether it is high." if lang == "en" else "لم أجد قراءات حرارة لوحدة CRAC، لذلك لا أستطيع التحقق مما إذا كانت مرتفعة.",
            lang,
            "FALLBACK",
            False,
            sources=[{"ref": "F1", "text": "Temperature readings for CRAC units — no readings"}],
            sufficient=False,
        )

    latest = temp_rows[0]
    latest_temp = float(latest["value"])
    reading = _with_unit(f"{latest_temp:.2f}", latest.get("unit"))
    if alert_cfg is None:
        return _reply("The configured HVAC temperature rule is unavailable, so I cannot validate a threshold." if lang == "en" else "قاعدة حد حرارة التكييف غير متاحة، لذلك لا أستطيع التحقق من الحد.",
                       lang, "FALLBACK", False,
                       sources=[{"ref": "F1", "text": f"Temperature readings for {latest['asset_name']} — latest {reading} at {latest['ts']}"}],
                       sufficient=False)
    threshold_key = "server_temp_warn" if latest["zone"] == "Server Room" else "hvac_temp_warn"
    threshold = float(ALERT_THRESHOLDS[threshold_key])   # the Config box's dict, the same object as alert_config.T (G-69)
    try:
        alert_rows = reads.latest_high_temp_alert(latest["asset_id"])
    except access.AccessDenied:
        alert_rows = []                                  # equipment access without alert access: the reading only
    alert = alert_rows[0] if alert_rows else None
    high = latest_temp > threshold
    limit = _with_unit(f"{threshold:g}", latest.get("unit"))
    passed = _grounding_compute(True, rows=temp_rows)
    asset_name = latest["asset_name"]
    answer = (
        f"{asset_name} temperature is above its configured {limit} warning threshold: the latest reading was {reading} at {latest['ts']} [F1]."
        if high and lang == "en" else (
            f"{asset_name} temperature is not above its configured {limit} warning threshold: latest reading {reading} at {latest['ts']} [F1]."
            if not high and lang == "en" else (
                f"حرارة {asset_name} أعلى من حد التحذير المهيأ {limit}: آخر قراءة {reading} في {latest['ts']} [F1]."
                if high else f"حرارة {asset_name} ليست أعلى من حد التحذير المهيأ {limit}: آخر قراءة {reading} في {latest['ts']} [F1]."
            )
        )
    )
    if alert is not None and high:
        answer += (" The high-temperature alert was raised at " if lang == "en" else " وتم إنشاء تنبيه ارتفاع الحرارة في ") + f"{alert['first_ts']} [F2]."
    sources = [{"ref": "F1", "text": f"Temperature readings for {asset_name} — latest {reading} at {latest['ts']}; "
                                         f"configured warning threshold {limit}"}]
    if alert is not None:
        sources.append({"ref": "F2", "text": f"High-temperature alert for {asset_name} — {alert['title']}, first raised {alert['first_ts']}"})
    extra = {"count": 1, "asset_name": asset_name, "threshold": threshold,
             "session_state": {"last_alert_id": alert['alert_id'] if alert else None}}
    if alert is not None and alert['alert_id']:
        extra['alert_id'] = int(alert['alert_id'])
    return _noted(_reply(answer, lang, "FALLBACK", passed, sources, hours=body.hours, extra=extra),
                  freshness.record_note(latest["ts"], "telemetry", lang, info))


def _lang(text: str) -> str:
    return "ar" if re.search(r"[\u0600-\u06FF]", text) else "en"


def _reply(answer, lang, source, passed, sources=None, sufficient=True, hours=None, extra=None):
    return {
        "answer": answer,
        "language": lang,
        "source": source,
        "grounding": {"passed": bool(passed)},
        "sources": sources or [],
        "data_sufficient": sufficient,
        "window": {"hours": hours} if hours else None,
        **(extra or {}),
    }


# Wording owner-approved 2026-12-09 (Arabic not yet native-reviewed): change it here only.
OUT_OF_SCOPE = {
    "en": "That is outside what I can answer from the connected data. I can answer questions about after-hours door "
          "openings, offline devices, alerts, open incidents, offline cameras, and temperature or humidity readings. "
          "For example: \"Which doors opened after hours? Please give a start and end date.\"",
    "ar": "هذا خارج ما يمكنني الإجابة عنه من البيانات المتصلة. يمكنني الإجابة عن أسئلة حول فتح الأبواب خارج ساعات "
          "العمل، والأجهزة غير المتصلة، والتنبيهات، والحوادث المفتوحة، والكاميرات غير المتصلة، وقراءات الحرارة أو "
          "الرطوبة. مثال: \"ما الأبواب التي فُتحت خارج ساعات العمل؟ من فضلك حدّد تاريخ البداية والنهاية.\"",
}
# A restricted account asked for an analysis outside its building/system scope (also recognised by the conversation layer).
SCOPE_DENIED = {"en": "This analysis is not available for the selected account scope.",
                "ar": "هذا التحليل غير متاح ضمن نطاق حسابك."}
# Step 3: three different alert numbers. Chat's record counts say so; the dashboard's event tiles are answered by the same shared read.
ALERT_COUNT_NOTE = {"en": "This counts stored alert records; the dashboard's \"Alerts raised\" and \"Critical events\" tiles count events.",
                    "ar": "هذا يعد سجلات التنبيهات المخزنة؛ أما بطاقتا \"Alerts raised\" و\"Critical events\" في لوحة المتابعة فتعدّان الأحداث."}
# G-21: analytics reasons/limitations are English; say so inside Arabic replies instead of translating them here.
AR_REASON_NOTE = "السبب (بالإنجليزية):"

# Words that name one system; the fixed incident list has no system filter, so such questions are out of scope.
_SYSTEM_WORDS = ("network", "hvac", "cctv", "camera", "access", "door", "fire", "crac", "air handler", "switch",
                 "شبك", "تكييف", "كاميرا", "حريق", "باب", "أبواب", "دخول")


def _out_of_scope(lang):
    return _reply(OUT_OF_SCOPE[lang], lang, "RULES", False, sufficient=False, extra={"session_state": {"last_assets": []}})


_MODEL_UNAVAILABLE = "The language model was unavailable; this answer was computed without it by the deterministic fallback."


def _model_unavailable(response, lang):
    """Say plainly that the model was down; the deterministic result itself is left unchanged."""
    note = _MODEL_UNAVAILABLE if lang == "en" else "نموذج اللغة غير متاح حالياً؛ أُعدّت هذه الإجابة دونه بالمسار الحتمي."
    return {**response, "answer": f"{response['answer']}\n\n{note}",
            "limitations": [*(response.get("limitations") or []), _MODEL_UNAVAILABLE]}


def _parse_after_local(text: str, lang: str):
    """The user-stated "after" clock time of a door question (default 20:00). Returns (time, None) or, when the time is
    ambiguous (a bare hour without AM/PM), (default, clarification reply). Code only: the model never supplies it."""
    from datetime import time
    after_local = time(20, 0)
    normalized_text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    clock24 = re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)", normalized_text)
    clock12 = re.search(r"(?i)(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm|صباح(?:اً|ا)?|مساء(?:ً|ا)?)", normalized_text)
    if clock12:
        hour = int(clock12.group(1)) % 12
        marker = clock12.group(3).lower()
        if marker == "pm" or marker.startswith("مساء"):
            hour += 12
        after_local = time(hour, int(clock12.group(2) or "0"))
    elif clock24:
        after_local = time(int(clock24.group(1)), int(clock24.group(2)))
    elif re.search(r"(?i)(after|بعد)\s*(1[0-2]|0?[1-9])\b", normalized_text):
        message = ("Please specify AM or PM for that clock time."
                   if lang == "en" else "من فضلك حدّد صباحاً أم مساءً لهذا الوقت.")
        return after_local, _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
    return after_local, None


_TASHKEEL = re.compile("[\u064b-\u065f\u0670]")


def _match_text(text: str) -> str:
    """Lower-cased text with Arabic tashkeel removed, for keyword matching only (the original question is kept)."""
    return _TASHKEEL.sub("", text).lower()


def _door_offline_intent(low: str) -> tuple[bool, bool]:
    door = ("door" in low or "doors" in low or "باب" in low or "أبواب" in low) and any(
        word in low for word in ("open", "opened", "after", "8 pm", "20:00", "مساء", "فتح"))
    offline = ("offline" in low or "غير متصل" in low or "انقطاع" in low) and any(
        word in low for word in ("device", "devices", "asset", "assets", "most", "highest", "incident",
                                 "frequency", "frequent", "أجهزة", "الأجهزة", "أكثر"))
    return door, offline


def _operational_query(text: str, lang: str, *, analytics, model_provider=None, use_llm=True,
                       building_code_override: str | None = None,
                       allowed_systems: list[str] | tuple[str, ...] | None = None,
                       authorization=None):
    """Route the two G1 questions through bounded tools and deterministic analytics (the Analytics box API)."""
    from datetime import date, time

    low = _match_text(text)
    door_intent, offline_intent = _door_offline_intent(low)
    if not door_intent and not offline_intent:
        return None
    if allowed_systems is not None:
        eligible = {"ACCESS_CONTROL"} if door_intent else {"NETWORKING", "CCTV"}
        allowed_systems = [system for system in allowed_systems if system in eligible]
    if door_intent and offline_intent:
        message = ("Please ask about door openings or offline devices separately so I can choose the right analysis."
                   if lang == "en" else "من فضلك اسأل عن فتح الأبواب أو الأجهزة غير المتصلة كلٌّ على حدة لاختيار التحليل الصحيح.")
        return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    date_tokens = tool_router.explicit_dates(text)
    after_local = time(20, 0)
    if door_intent:
        after_local, clarification = _parse_after_local(text, lang)
        if clarification is not None:
            return clarification

    from_model = False
    model_down = False
    start_date = end_date = None
    building_code = building_code_override
    if model_provider is not None and use_llm:
        try:
            reply = model_provider.complete(
                messages=[{"role": "system", "content": TOOL_ROUTER_PROMPT}, {"role": "user", "content": text}],
                tools=OPERATIONAL_ANALYTICS_TOOLS,
                options=model_options("chat_tool_router"),   # provider tuning owned by the Model box (G-56)
            )
        except ModelError as exc:     # a typed Model outcome (unavailable, timeout, malformed)
            model_down, model_error = True, type(exc).__name__
        except Exception as exc:      # not a typed outcome (a provider bug): the same fallback, type name only (G-79)
            model_down, model_error = True, type(exc).__name__
        if model_down:
            log.warning("chat model unavailable (%s); using the deterministic fallback", model_error)
            return _model_unavailable(_operational_query(
                text, lang, analytics=analytics, use_llm=False, building_code_override=building_code_override,
                allowed_systems=allowed_systems, authorization=authorization), lang)
        try:
            calls = tuple(getattr(reply, "tool_calls", ()) or ())
            expected_tool = "analyze_after_hours_doors" if door_intent else "rank_offline_devices"
            if len(calls) == 1 and calls[0].name == expected_tool and isinstance(calls[0].arguments, dict):
                args = calls[0].arguments
                allowed = {"start_date", "end_date", "building_code"}
                if set(args) <= allowed and isinstance(args.get("start_date"), str) and isinstance(args.get("end_date"), str):
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args["start_date"]) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args["end_date"]):
                        raise ValueError("tool dates must use YYYY-MM-DD")
                    if len(date_tokens) < 2 or args["start_date"] != date_tokens[0] or args["end_date"] != date_tokens[1]:
                        raise ValueError("tool dates must match the first explicit date range in the user's request")
                    start_date, end_date = date.fromisoformat(args["start_date"]), date.fromisoformat(args["end_date"])
                    building_code = building_code_override or args.get("building_code")
                    if building_code is not None and (not isinstance(building_code, str) or not 1 <= len(building_code) <= 64):
                        raise ValueError("tool building_code is invalid")
                    from_model = True
        except Exception:
            # The bounded model path is optional; explicit-date deterministic routing remains available.
            start_date = end_date = None
            building_code = building_code_override

    if not from_model:
        date_tokens = tool_router.explicit_dates(text)
        if len(date_tokens) < 2:
            message = ("Please include a start and end date in YYYY-MM-DD format so I can run this historical analysis."
                       if lang == "en" else "من فضلك أرسل تاريخ البداية والنهاية بصيغة YYYY-MM-DD لإجراء التحليل التاريخي.")
            return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
        try:
            start_date, end_date = date.fromisoformat(date_tokens[0]), date.fromisoformat(date_tokens[1])
        except ValueError as exc:
            return _reply(f"I cannot compute this query: {exc}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام. {AR_REASON_NOTE} {exc}.",
                          lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    return _run_analytics(door_intent, start_date, end_date, lang, analytics=analytics, building_code=building_code,
                          after_local=after_local, allowed_systems=allowed_systems, authorization=authorization,
                          from_model=from_model)


def _run_analytics(door_intent, start_date, end_date, lang, *, analytics, building_code, after_local, allowed_systems,
                   authorization, from_model, system_note=None):
    """Execute one typed analysis through the Analytics API and phrase the grounded answer. Shared by the keyword path and
    the model-selected path, so both give the same numbers, evidence and limits. ``system_note``: the system the user
    narrowed an offline ranking to, named in the answer."""
    from collections import Counter
    effective = access.scoped(authorization, ("analytics.run",))
    if authorization is not None:
        if effective is None:
            raise access.AccessDenied("analytics")
        if not effective.is_unrestricted:              # never read a system the analytics permission does not cover
            eligible = {"ACCESS_CONTROL"} if door_intent else {"NETWORKING", "CCTV"}
            wanted = eligible if allowed_systems is None else set(allowed_systems)
            if not effective.has_all_systems:
                wanted = wanted & set(effective.system_codes)
            if not wanted:
                raise access.AccessDenied("analytics")
            allowed_systems = sorted(wanted)
        authorization = effective
    try:
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if door_intent:
            result = analytics.execute("doors.after_hours", start_date, end_date,
                building_code=building_code, after_local=after_local, systems=allowed_systems,
                authorization=authorization)
            counts = Counter((row["building_code"], row["asset_code"], row["door"]) for row in result["rows"])
            summary = "; ".join(f"{building}/{door}: {count}" for (building, _, door), count in sorted(counts.items())) or (
                "no matching stored events" if lang == "en" else "لا توجد أحداث مخزنة مطابقة")
            after = after_local.isoformat(timespec="minutes")
            answer = (f"In the Core records currently available, I found {result['total_rows']} explicit door-open events "
                      f"at or after {after} local time from {start_date} through {end_date}. {summary}. "
                      "Upstream history completeness is unverified." if lang == "en" else
                      f"في سجلات Core المتاحة حالياً وجدتُ {result['total_rows']} من أحداث فتح الأبواب الصريحة "
                      f"في الساعة {after} بالتوقيت المحلي أو بعدها من {start_date} حتى {end_date}. {summary}. "
                      "اكتمال السجل التاريخي لدى المصدر غير متحقق منه.")
            refs = [ev for row in result["rows"] for ev in row["evidence_refs"]]
        else:
            result = analytics.execute("devices.offline_frequency", start_date, end_date,
                building_code=building_code, systems=allowed_systems,
                authorization=authorization)
            rows = result["rows"]
            if rows:
                top = rows[0]["offline_incidents"]
                leaders = [row for row in rows if row["offline_incidents"] == top]
                summary = "; ".join(f"{row['device']} ({row['offline_incidents']})" for row in leaders)
                answer = (f"In the Core records currently available from {start_date} through {end_date}, "
                          f"the highest explicit offline-incident count is {top}: {summary}. "
                          "Repeated starts within an outage count once; upstream history completeness is unverified."
                          if lang == "en" else
                          f"في سجلات Core المتاحة حالياً من {start_date} حتى {end_date}، "
                          f"أعلى عدد صريح لحوادث الانقطاع هو {top}: {summary}. "
                          "بدايات الانقطاع المتكررة خلال الانقطاع نفسه تُحسب مرة واحدة؛ اكتمال السجل التاريخي لدى المصدر غير متحقق منه.")
            else:
                answer = (f"No explicit offline-start transitions were found in the Core records from {start_date} "
                          f"through {end_date}. Upstream history completeness is unverified." if lang == "en" else
                          f"لم أجد بدايات انقطاع صريحة في سجلات Core من {start_date} حتى {end_date}. "
                          "اكتمال السجل التاريخي لدى المصدر غير متحقق منه.")
            if system_note:
                answer += (f" Scope: {system_note} devices only." if lang == "en" else f" النطاق: أجهزة {system_note} فقط.")
            refs = [ev for row in rows for ev in row["evidence_refs"]]
        missing_row_evidence = any(not row.get("evidence_refs") for row in result.get("rows", []))
        if result.get("status") not in {"COMPLETE", "PARTIAL"} or missing_row_evidence:
            reason = ("A result row is missing its source evidence references." if missing_row_evidence else
                      (result.get("limitations") or ["The available data cannot support this analysis."])[0])
            answer = (f"I cannot compute this analysis: {reason}" if lang == "en" else
                      f"لا أستطيع حساب هذا التحليل. {AR_REASON_NOTE} {reason}")
            limitations = list(result["limitations"])
            if missing_row_evidence:
                limitations.append(reason)
            return _reply(answer, lang, "DETERMINISTIC_ANALYTICS", False, [], sufficient=False,
                          extra={"result": result, "limitations": limitations,
                                 "data_as_of": result["data_as_of"],
                                 "tool_routing": "MODEL_TOOL" if from_model else "DETERMINISTIC_FALLBACK"})
        source_rows = [{"ref": f"E{i + 1}", "text": f"Core event_id={item['event_id']}; source_event_id={item['source_event_id']}; source={item['source_code']}"}
                       for i, item in enumerate(refs[:50])]
        if len(result["rows"]) > 200:
            result["rows"] = result["rows"][:200]
            result["truncated"] = True
            result["status"] = "PARTIAL"
            result["canonical_complete"] = False
            result["limitation_codes"].append("ROWS_TRUNCATED")
            result["limitation_details"].append({"code": "ROWS_TRUNCATED",
                "message": "Chat response shows only the first 200 result rows."})
            result["limitations"].append("Chat response shows the first 200 result rows; aggregate counts use the full query result.")
        if len(refs) > 50:
            result["limitations"].append("Chat citation list shows the first 50 event references; row-level evidence_refs remain in the result.")
        reply = _reply(answer, lang, "DETERMINISTIC_ANALYTICS", True, source_rows,
                       sufficient=result.get("complete") is True, extra={"result": result,
                       "limitations": result["limitations"], "data_as_of": result["data_as_of"],
                       "tool_routing": "MODEL_TOOL" if from_model else "DETERMINISTIC_FALLBACK"})
        systems = tuple(allowed_systems) if allowed_systems else (("ACCESS_CONTROL",) if door_intent else ("NETWORKING", "CCTV"))
        info = None
        recent = not result["rows"] or end_date >= freshness.now().date() - timedelta(days=1)
        if recent and hasattr(analytics, "chat_reads"):      # an analytics object without reads cannot say how old data is
            with _open_reads(analytics, _ReadScope(building_code, systems, authorization)) as reads:
                info = reads.data_freshness()
        seen = [at for at in map(freshness.parse, ((info or {}).get("latest_by_system") or {}).values()) if at]
        if info is not None and (not seen or end_date >= min(seen).date()):   # the system silent longest decides
            _noted(reply, freshness.feed_note(info, lang, systems))
        return reply
    except ValueError as exc:
        reason = str(exc).rstrip(".")  # the message may already end with a full stop
        return _reply(f"I cannot compute this query: {reason}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام. {AR_REASON_NOTE} {reason}.",
                      lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
    except PermissionError as exc:
        return _reply(SCOPE_DENIED[lang], lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)


def _last_alert_id(session_state):
    if not isinstance(session_state, dict):
        return None
    value = session_state.get("last_alert_id")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _last_incident_id(session_state):
    if not isinstance(session_state, dict):
        return None
    value = session_state.get("last_incident_id")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _looks_like_fix_question(low: str) -> bool:
    needles = [
        "fix", "repair", "solve", "how to fix", "how to repair", "what to do", "do now",
        "ازاي نصلح", "ازاي نصلح ده", "اصلح", "إصلاح", "صلح", "حل", "تطبيق", "action"
    ]
    return any(n in low for n in needles)


def _alert_fix(reads, body, lang, alert_id):
    if recs is None:
        return _reply(
            "I can only show evidence-matched playbook suggestions if the alert is still in the database." if lang == "en"
            else "أستطيع اقتراح إجراءات playbook المعتمدة فقط إذا كان التنبيه ما يزال موجوداً في قاعدة البيانات.",
            lang, "DATABASE", False, sufficient=False,
        )

    alert = reads.get_alert(alert_id)
    if alert is None:
        return _reply(
            "I couldn’t find that alert in the database, so there are no playbook suggestions to show." if lang == "en"
            else "لم أجد هذا التنبيه في قاعدة البيانات، لذلك لا توجد إجراءات playbook معتمدة لعرضها.",
            lang, "DATABASE", False, sufficient=False,
        )

    try:
        rec = recs.recommend(alert)
    except Exception:
        rec = {"recommendations": [], "probable_causes": [], "limitations": ["Not available"]}

    items = rec.get("recommendations") or []
    if not items:
        text = "There are no evidence-matched playbook suggestions for that alert in the database." if lang == "en" else "لا توجد اقتراحات playbook مدعومة بالأدلة لهذا التنبيه في قاعدة البيانات."
        return _reply(text, lang, "DATABASE", True, sufficient=True, extra={"alert_id": alert_id, "session_state": {"last_alert_id": alert_id}})

    lines = [
        "Playbook suggestions for this alert (provisional unless an approval record is shown):" if lang == "en" else "اقتراحات playbook لهذا التنبيه (مبدئية ما لم يظهر سجل اعتماد):",
    ]
    sources = []
    for idx, item in enumerate(items[:5], 1):
        text = item.get("text") or item.get("action") or item.get("title") or item.get("action_id")
        reason = item.get("basis") or item.get("because") or ""
        if isinstance(reason, (list, tuple)):   # describe() lines from the playbook: plain words for the user
            reason = "; ".join(alert_cfg.plain_fact(str(line)) if alert_cfg else str(line) for line in reason)
        state = "APPROVED" if item.get("status") == "approved" and item.get("approver") and item.get("approval_reference") else "PROVISIONAL"
        suffix = f" — {reason}" if reason else ""
        lines.append(f"- [Q{idx}] [{state}] {text}{suffix}")
        origin = str(item.get("derived_by") or "PLAYBOOK").replace("_", " ").lower()
        sources.append({"ref": f"Q{idx}", "text": f"{state} playbook suggestion: {text}" + (f" — reason: {reason}" if reason else "")
                                                  + f"; source: {origin}"})

    response = _reply("\n".join(lines), lang, "DATABASE", True, sources, hours=body.hours, extra={
        "alert_id": alert_id,
        "session_state": {"last_alert_id": alert_id},
    })
    return response


def suggested_questions(authz):
    """GET /chat/questions: the widget's suggestions, only those the caller's scope can answer."""
    # demo dates: replace before a customer install (G-35)
    suggested = [   # each one reaches a checked path (tests/unit/test_chat_step6.py)
        "Which doors opened after hours from 2026-11-01 to 2026-11-07?",
        "Which devices went offline most often from 2026-11-01 to 2026-11-07?",
        "How many open alerts are there?",
        "Are there any open incidents?",
        "Which cameras are offline right now?",
        "What is the temperature of CRAC Unit 1?",
    ]
    if authz is not None and not authz.is_unrestricted:
        # restricted chat answers only the two scoped tools (anything else is 403): offer only those in scope
        needs = ({"ACCESS_CONTROL"}, {"NETWORKING", "CCTV"})
        suggested = [q for q, need in zip(suggested, needs) if authz.has_all_systems or need & authz.system_codes]
    return {
        "questions": suggested,
        "extra": [],
        "intents": ["grounded_db_questions"],
    }


@dataclass(frozen=True)
class _ReadScope:
    """The scope every Chat read runs in: ``building_code`` (None = all buildings) and ``allowed_systems`` (None = all)."""
    building_code: str | None = None
    allowed_systems: tuple[str, ...] | None = None
    authorization: object = None


def _open_reads(analytics, scope: _ReadScope):
    """Every read goes through the permission guard (``access``)."""
    return access.guarded_reads(analytics, scope.authorization, building_code=scope.building_code, allowed_systems=scope.allowed_systems)


def _feed_note(reads, lang, systems=None):
    return freshness.feed_note(reads.data_freshness(), lang, systems)


def _with_notes(reply: dict) -> dict:
    """Append the code-written freshness warnings to a router reply (conversation mode appends its own)."""
    notes = reply.pop("notes", None)
    if notes:
        reply["answer"] = "\n\n".join([reply["answer"], *notes])
    return reply


def _noted(reply: dict, *notes) -> dict:
    kept = list(dict.fromkeys([*reply.get("notes", []), *(n for n in notes if n)]))
    if kept:
        reply["notes"] = kept
    return reply


def _unknown_building_reply(lang):
    return _reply("I do not know that building code, so I cannot answer for it." if lang == "en"
                  else "لا أعرف رمز المبنى هذا، لذلك لا أستطيع الإجابة عنه.",
                  lang, "DATABASE", False, sufficient=False)


def answer(body, *, analytics, model_provider, use_llm_default, identity, db_errors=(), authorization=None, scoped_systems=None,
           discovery=None, source_status=None):
    """POST /chat in router mode (see ``_answer``), with the permission refusal and the freshness warnings applied."""
    try:
        return _with_notes(_answer(body, analytics=analytics, model_provider=model_provider, use_llm_default=use_llm_default,
                                   identity=identity, db_errors=db_errors, authorization=authorization,
                                   scoped_systems=scoped_systems, discovery=discovery, source_status=source_status))
    except access.AccessDenied:
        lang = _lang(body.message.strip())
        return _reply(SCOPE_DENIED[lang], lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)


def is_discovery_question(text: str, discovery, source_status) -> bool:
    """The one keyword route to the discovery tool, for both chat modes. The door / offline analyses keep their questions."""
    low = _match_text(text.strip())
    return (discovery is not None and source_status is not None and discovery_tool.is_question(low)
            and not any(_door_offline_intent(low)))


def _answer(body, *, analytics, model_provider, use_llm_default, identity, db_errors=(), authorization=None, scoped_systems=None,
           discovery=None, source_status=None):
    """POST /chat: one question -> one answer dict. Raises ChatInvalid (blank message), ChatScopeRequired (a restricted
    user asked something no scoped tool answers), ChatUnavailable (a database error; only its type name is logged)."""
    text = body.message.strip()
    if not text:
        raise ChatInvalid("message is required")
    low = _match_text(text)
    lang = _lang(text)
    session_state = body.session_state or {}
    if is_discovery_question(text, discovery, source_status):
        # Keyword-routed, never the model: discovery node names must not reach a prompt (discovery_tool docstring)
        text_out, result, cites = discovery_tool.answer_question(low, body, discovery=discovery, source_status=source_status,
                                                                 identity=identity, authorization=authorization)
        return _reply(text_out, lang, "DISCOVERY", result["status"] != "INSUFFICIENT_DATA", cites, sufficient=result["status"] == "COMPLETE",
                      extra={"result": result, "limitations": result["limitations"], "data_as_of": result["data_as_of"],
                             "tool_routing": "DETERMINISTIC_TOOL"})

    def run_operational(*args, **kwargs):
        # The Analytics API owns its database access; chat passes no cursor (G-70).
        try:
            return _operational_query(*args, analytics=analytics, **kwargs)
        except db_errors as exc:  # noqa: F821
            log.warning("chat database error: %s", type(exc).__name__)
            raise ChatUnavailable("Database unavailable")

    authz = authorization
    requested_building = body.building_code
    if authz is not None and not requested_building and not authz.has_all_buildings:
        try:
            authorized_buildings = identity.building_codes(authz.building_ids)
        except db_errors as exc:  # noqa: F821
            log.warning("chat database error: %s", type(exc).__name__)
            raise ChatUnavailable("Database unavailable")
        if len(authorized_buildings) == 1:
            requested_building = authorized_buildings[0]
        elif len(authorized_buildings) > 1:
            return _reply(
                "Please choose one of your authorized buildings before I run this analysis."
                if lang == "en" else "من فضلك اختر أحد المباني المصرح بها قبل تشغيل هذا التحليل.",
                lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
    if authz is not None and not authz.is_unrestricted:
        scoped_systems = scoped_systems if scoped_systems is not None else sorted(authz.system_codes)
        scoped_answer = run_operational(
            text, lang, model_provider=None, use_llm=False,
            building_code_override=requested_building, allowed_systems=scoped_systems,
            authorization=authz)
        if scoped_answer is None:
            # Not widened in step 3 (owner decision, RBAC): a restricted caller gets only the scoped typed tools. The shared
            # reads CAN run inside a building/system scope (``_ReadScope``, ``ChatReadsImpl``), so opening more topics to
            # restricted roles is a policy change here and in the gateway's ``chat_scope_error``, not new SQL.
            raise ChatScopeRequired("This question is not supported by a safely scoped chat analysis.")
        return scoped_answer

    use_llm = use_llm_default if body.use_llm is None else body.use_llm
    model_down = False
    skip_model = _looks_like_fix_question(low) and _last_alert_id(session_state) is not None   # a follow-up, not a new tool call
    if model_provider is not None and use_llm and not skip_model:
        selection = tool_router.select_tool(text, model_provider)
        if selection.status == "unavailable":
            log.warning("chat model unavailable (%s); using the deterministic fallback", selection.reason)
            model_down = True
        elif selection.status == "tool":
            try:
                routed = _run_selected_tool(selection, text, lang, body, analytics=analytics, authorization=authz)
            except db_errors as exc:  # noqa: F821
                log.warning("chat database error: %s", type(exc).__name__)
                raise ChatUnavailable("Database unavailable")
            if routed is not None:
                return routed
        else:
            log.info("chat model selection not used (%s); using the deterministic routing", selection.status)

    response = _deterministic_answer(text, low, lang, body, session_state, analytics=analytics, authz=authz,
                                     run_operational=run_operational, db_errors=db_errors,
                                     scope=_ReadScope(body.building_code, None, authz))
    return _model_unavailable(response, lang) if model_down else response


def _day_range_reply(lang):
    message = ("Please tell me the period to analyse: a start and end date in YYYY-MM-DD format, or a range such as "
               "today, yesterday, the last 7 days, this month or last month."
               if lang == "en" else
               "من فضلك حدّد الفترة المطلوبة: تاريخ البداية والنهاية بصيغة YYYY-MM-DD، أو فترة مثل اليوم أو أمس أو آخر 7 أيام "
               "أو هذا الشهر أو الشهر الماضي.")
    return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)


def _run_selected_tool(selection, text, lang, body, *, analytics, authorization):
    """Execute ONE validated model selection through the existing read services. Returns the reply, or None when the
    selection cannot be used (the caller then routes deterministically). The model chose the tool and arguments only;
    every number below comes from the Analytics box."""
    spec = tool_router.REGISTRY[selection.tool]
    args = selection.args
    try:
        tool_router.authorize(spec, authorization)
        low = _match_text(text)

        if selection.tool in ("analyze_after_hours_doors", "rank_offline_devices"):
            door = selection.tool == "analyze_after_hours_doors"
            after_local, clarification = _parse_after_local(text, lang) if door else (None, None)
            if clarification is not None:
                return {**clarification, "tool_routing": "MODEL_TOOL"}
            dates = tool_router.resolve_dates(text, args, tool_router.today_local())
            if dates is None:
                return {**_day_range_reply(lang), "tool_routing": "MODEL_TOOL"}
            system = args.get("system")
            reply = _run_analytics(
                door, dates[0], dates[1], lang, analytics=analytics,
                building_code=body.building_code or args.get("building_code"), after_local=after_local,
                allowed_systems=[system] if system else None, authorization=authorization, from_model=True,
                system_note=system)
            return reply

        if selection.tool == "list_open_incidents" and any(word in low for word in _SYSTEM_WORDS):
            return {**_out_of_scope(lang), "tool_routing": "MODEL_TOOL"}     # the incident list has no system filter (G-30)

        if selection.tool == "list_offline_cameras" and _ALERT_WORD.search(low):
            return None                              # an alert question: the deterministic routing answers from alerts

        with _open_reads(analytics, _ReadScope(body.building_code, None, authorization)) as reads:
            if reads.unknown_building:
                return {**_unknown_building_reply(lang), "tool_routing": "MODEL_TOOL"}
            if selection.tool == "count_alerts":
                hours = body.hours if body.hours is not None else args.get("hours")
                if args.get("severity") == "critical" and not args.get("open_only"):
                    reply = _alert_event_core(reads, lang, "critical_alerts", hours)    # the dashboard's Critical events
                else:
                    reply = _alert_count_core(reads, lang, args.get("severity"), bool(args.get("open_only")), hours)
                reply = _with_filter_note(reply, lang, low)
            elif selection.tool == "list_open_incidents":
                reply = _incident_list(reads, body, lang)
            elif selection.tool == "list_offline_cameras":
                reply = _camera_core(reads, lang)
            elif _is_crac_high_question(low):
                reply = _hvac_temp_higher_fallback(reads, body, lang)       # reading vs its configured threshold
            else:
                reply = _metric_core(reads, lang, args["metric"], args["target"])
        return {**reply, "tool_routing": "MODEL_TOOL"}
    except (tool_router.InvalidSelection, tool_router.ToolNotPermitted) as exc:
        log.info("chat model selection rejected (%s)", type(exc).__name__)
        return None


def _metric_against_threshold(reads, body, lang, target):
    """The newest temperature of an HVAC asset or zone against its configured warning threshold (the alert engine's own rule:
    the server-room threshold in the Server Room, the HVAC one elsewhere). None when no configured threshold applies."""
    info = reads.data_freshness()
    row, status = reads.metric_latest("temperature", target)
    if status != "ok" or row.get("system") != "HVAC" or str(row.get("unit") or "C").lower() not in _CELSIUS:
        return None                                   # the configured thresholds are in Celsius
    threshold = float(ALERT_THRESHOLDS["server_temp_warn" if row.get("location_name") == "Server Room" else "hvac_temp_warn"])
    value, name, ts = float(row["value"]), row["asset_name"], row["ts"]
    reading, limit = _with_unit(f"{value:.2f}", row.get("unit")), _with_unit(f"{threshold:g}", row.get("unit"))
    if lang == "en":
        answer = (f"{name} temperature is {'above' if value > threshold else 'not above'} its configured {limit} warning "
                  f"threshold: latest reading {reading} at {ts} [Q1].")
    else:
        answer = (f"حرارة {name} {'أعلى' if value > threshold else 'ليست أعلى'} من حد التحذير المهيأ {limit}: "
                  f"آخر قراءة {reading} في {ts} [Q1].")
    source = {"ref": "Q1", "text": f"Temperature readings for {name} — latest {reading} at {ts}; configured warning threshold {limit}"}
    return _noted(_reply(answer, lang, "DATABASE", _grounding_compute(True, rows=[row]), [source], hours=body.hours,
                         extra={"count": 1, "metric": "temperature", "value": value, "ts": str(ts), "asset_name": name, "threshold": threshold}),
                  freshness.record_note(ts, "telemetry", lang, info))


def _is_crac_high_question(low: str) -> bool:
    return "crac" in low and "temperature" in low and ("high" in low or "hot" in low or "ارتفاع" in low or "مرتفعة" in low)


def _deterministic_answer(text, low, lang, body, session_state, *, analytics, authz, run_operational, db_errors, scope):
    """The keyword routing (no model): typed analytics for doors/offline, the fixed Analytics-box reads, else OUT_OF_SCOPE."""
    try:
        operational = run_operational(
            text, lang, model_provider=None, use_llm=False,
            building_code_override=body.building_code, authorization=authz)
        if operational is not None:
            return operational
        with _open_reads(analytics, scope) as reads:
            if reads.unknown_building:
                return _unknown_building_reply(lang)
            # Legacy model-authored SQL is intentionally not a fallback. Unsupported
            # questions continue through the deterministic handlers below and otherwise
            # receive the existing unsupported response.

            if "how many" in low or "كم" in low or "count" in low or "عدد" in low:
                if "alert" in low or "تنبيه" in low or "إنذار" in low:
                    return _with_filter_note(_alert_count_answer(reads, body, lang, text), lang, low)

            if _looks_like_fix_question(low):
                last_alert_id = _last_alert_id(session_state)
                if last_alert_id is not None:
                    return _alert_fix(reads, body, lang, last_alert_id)

            if "camera" in low or "كاميرا" in low or "offline" in low or "غير متصلة" in low or "لا تعمل" in low:
                camera_answer = _camera_question(reads, body, lang, low)
                if camera_answer is not None:
                    return camera_answer

            if _is_crac_high_question(low):
                return _hvac_temp_higher_fallback(reads, body, lang)

            if "temperature" in low or "حرارة" in low or "temp" in low:
                temp_answer = _metric_question(reads, body, lang, low)
                if temp_answer is not None:
                    return temp_answer

            if "humidity" in low or "رطوبة" in low:
                humidity_answer = _humidity_question(reads, body, lang, low)
                if humidity_answer is not None:
                    return humidity_answer

            if "incident" in low or "الحوادث" in low or "حوادث" in low:
                if any(word in low for word in _SYSTEM_WORDS):
                    return _out_of_scope(lang)      # the incident list cannot filter by system (G-30)
                return _incident_list(reads, body, lang)

            if "alert" in low or "تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low:
                return _with_filter_note(_alert_count_answer(reads, body, lang, text), lang, low)

            return _out_of_scope(lang)
    except db_errors as exc:  # noqa: F821
        log.warning("chat database error: %s", type(exc).__name__)
        raise ChatUnavailable("Database unavailable")
