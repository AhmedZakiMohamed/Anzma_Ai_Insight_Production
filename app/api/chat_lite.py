"""
POST /chat, GET /chat/questions - the building assistant widget, answering from the unified schema.

  * doors after hours / devices offline -> typed analytics tools (model picks the tool if available, else deterministic)
  * alert counts (not critical: see OUT_OF_SCOPE), open incidents, offline cameras, temperature / humidity, CRAC
    temperature vs its configured threshold, playbook suggestions for the last alert -> fixed read-only queries
    (no model-written SQL)
  * anything else -> OUT_OF_SCOPE (source RULES), which lists what chat can answer
The response uses the field names chat-widget.js reads (answer, language, source, grounding, sources, ...).
"""
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from app.services import database_api
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

try:
    from app.domain.ai import recommendations as recs
    from app.adapters.database import db_adapter as da
    from app.domain.alerts import alert_config as alert_cfg
except Exception:  # pragma: no cover - fallback if a submodule is unavailable in a minimal env
    import traceback
    traceback.print_exc()          # never hide a failed import: it silently disables the grounded HVAC answer
    recs = None
    da = None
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


def _lookup_asset_name(cur, needle):
    if not needle:
        return None
    rows = _run_readonly_sql(cur, "SELECT asset_id, name FROM assets ORDER BY name")
    needle_l = needle.lower()
    for row in rows:
        if needle_l in row["name"].lower():
            return row["name"]
    return None


def _lookup_location_name(cur, needle):
    if not needle:
        return None
    rows = _run_readonly_sql(cur, "SELECT location_id, name FROM locations ORDER BY name")
    needle_l = needle.lower()
    for row in rows:
        if needle_l in row["name"].lower():
            return row["name"]
    return None


def _metric_latest(cur, metric_name, needle):
    needle = (needle or "").strip()
    if not needle:
        return None, "no_target"
    asset_name = _lookup_asset_name(cur, needle)
    location_name = _lookup_location_name(cur, needle)
    if location_name and (asset_name or "").lower() != needle.lower():
        asset_name = None              # "server room" means the room, not the "Server Room Reader" asset
    where = []
    params = [metric_name]
    if asset_name:
        where.append("a.name = %s")
        params.append(asset_name)
    elif location_name:
        where.append("l.name = %s")
        params.append(location_name)
    else:
        where.append("(a.name ILIKE %s OR l.name ILIKE %s)")
        params.extend([f"%{needle}%", f"%{needle}%"])
    sql = f"""
        SELECT a.name AS asset_name, l.name AS location_name, mt.name AS metric_name, t.ts, t.value
        FROM telemetry_records t
        JOIN metric_types mt ON mt.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        WHERE mt.name = %s AND ({' OR '.join(where)})
        ORDER BY t.ts DESC
        LIMIT 1
    """
    rows = _run_readonly_sql(cur, sql, tuple(params))
    if not rows:
        return None, "no_data"
    row = rows[0]
    return row, "ok"


def _humidity_question(cur, body, lang, msg_low):
    if "humidity" not in msg_low and "رطوبة" not in msg_low:
        return None
    return _metric_question(cur, body, lang, msg_low)


def _camera_question(cur, body, lang, msg_low):
    if "camera" not in msg_low and "كاميرا" not in msg_low and "offline" not in msg_low and "غير متصلة" not in msg_low and "لا تعمل" not in msg_low:
        return None

    sql = """
        WITH latest AS (
            SELECT er.asset_id,
                   er.ts,
                   et.name AS event_type,
                   ROW_NUMBER() OVER (PARTITION BY er.asset_id, et.name ORDER BY er.ts DESC) AS rn
            FROM event_records er
            JOIN event_types et ON et.event_type_id = er.event_type_id
            WHERE et.name IN ('camera_offline', 'camera_online')
        )
        SELECT a.asset_id, a.name AS asset_name,
               MAX(CASE WHEN l.event_type = 'camera_offline' THEN l.ts END) AS last_offline,
               MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END) AS last_online
        FROM latest l
        JOIN assets a ON a.asset_id = l.asset_id
        WHERE l.rn = 1
        GROUP BY a.asset_id, a.name
        HAVING MAX(CASE WHEN l.event_type = 'camera_offline' THEN l.ts END) > MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END)
            OR MAX(CASE WHEN l.event_type = 'camera_online' THEN l.ts END) IS NULL
        ORDER BY a.name
    """
    latest = _run_readonly_sql(cur, """SELECT max(er.ts) AS ts FROM event_records er
                                       JOIN event_types et ON et.event_type_id = er.event_type_id
                                       WHERE et.name IN ('camera_offline', 'camera_online')""")
    as_of = latest[0]["ts"] if latest else None
    if as_of is None:
        answer = ("No camera status events are stored, so I cannot tell which cameras are offline." if lang == "en"
                  else "لا توجد أحداث مخزنة لحالة الكاميرات، لذلك لا أستطيع تحديد الكاميرات غير المتصلة.")
        return _reply(answer, lang, "DATABASE", False, sources=[{"ref": "Q1", "text": "Camera status events — none stored"}],
                      sufficient=False, extra={"count": 0, "session_state": {"last_assets": []}})
    rows = _run_readonly_sql(cur, sql)
    passed = _grounding_compute(True, rows=rows)
    total = len(rows)
    names = ", ".join(r["asset_name"] for r in rows[:5])
    when = (f" as of {as_of} (latest camera status event)" if lang == "en" else f" حتى {as_of} (آخر حدث لحالة الكاميرات)")
    if lang == "en":
        answer = (f"There are no offline cameras{when}." if total == 0 else
                  f"There is 1 offline camera{when}: {names}." if total == 1 else
                  f"There are {total} offline cameras{when}: {names}.")
    else:
        answer = (f"لا توجد كاميرات غير متصلة{when}." if total == 0 else
                  f"توجد كاميرا واحدة غير متصلة{when}: {names}." if total == 1 else
                  f"يوجد {total} من الكاميرات غير المتصلة{when}: {names}.")
    sources = [{"ref": "Q1", "text": f"Camera status events up to {as_of} — {total} offline camera{'' if total == 1 else 's'}"}]
    return _reply(answer, lang, "DATABASE", passed, sources, extra={"count": total, "session_state": {"last_assets": [r["asset_name"] for r in rows]}})


def _metric_question(cur, body, lang, msg_low):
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
    row, status = _metric_latest(cur, metric, target)
    if status == "no_data":
        label = "humidity" if metric == "humidity" else "temperature"
        answer = f"There is no {label} data for that asset or zone in the database." if lang == "en" else f"لا توجد بيانات {label} لهذا الأصل أو المنطقة في قاعدة البيانات."
        return _reply(answer, lang, "DATABASE", True, sources=[{"ref": "Q1", "text": f"{metric.capitalize()} readings for that asset or zone — no readings"}],
                      sufficient=False, extra={"count": 0, "metric": metric, "target": target})
    timestamp = row["ts"]
    value = float(row["value"])
    label = "humidity" if metric == "humidity" else "temperature"
    answer = (
        f"The latest {label} reading for {row['asset_name']} is {value:.2f} at {timestamp}." if lang == "en" else f"آخر قراءة {label} لـ {row['asset_name']} هي {value:.2f} في {timestamp}."
    )
    passed = _grounding_compute(True, rows=[row])
    return _reply(answer, lang, "DATABASE", passed, [{"ref": "Q1", "text": f"{metric.capitalize()} readings for {row['asset_name']} — latest {value:.2f} at {timestamp}"}], extra={"count": 1, "metric": metric, "value": value, "ts": str(timestamp), "asset_name": row["asset_name"]})


def _alert_count_answer(cur, body, lang, message):
    low = message.lower()
    alert_re = re.compile(r"(?:alert|alerts|تنبيه|تنبيهات|إنذار|إنذارات|ال(?:ا?)رت|ال(?:ا?)لت|ال(?:ا?)لرت)")
    has_alert = bool(alert_re.search(low))
    severity = None
    open_only = False

    if has_alert and (("critical" in low and "alert" in low) or ("حرج" in low and ("تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low))):
        severity = "critical"
    elif has_alert and (("warning" in low and "alert" in low) or ("تحذير" in low and ("تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low))):
        severity = "warning"
    elif has_alert and (("info" in low and "alert" in low) or ("معل" in low and ("تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low))):
        severity = "info"
    elif has_alert and (("open" in low and "alert" in low) or ("مفتوح" in low and ("تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low))):
        open_only = True
    elif has_alert and any(k in low for k in ("total", "all", "overall", "إجمالي", "المجموع", "كل", "جميع", "عدد")):
        severity = None
        open_only = False

    if has_alert and (("open" in low and "alert" in low) or ("مفتوح" in low and ("تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low))):
        open_only = True
    if severity == "critical":
        # owner 2026-12-09 (G-24): the dashboard counts critical events, this would count alert records; the two
        # disagree until "alert" has one definition, so chat does not answer it
        return _out_of_scope(lang)

    count = _count_alerts(cur, severity=severity, open_only=open_only, hours=body.hours)
    if lang == "ar":
        label = "سجلات تنبيهات مفتوحة" if open_only else {"warning": "سجلات تنبيهات تحذيرية",
                                                         "info": "سجلات تنبيهات معلومات"}.get(severity, "سجلات تنبيهات")
        window = f" خلال آخر {body.hours} ساعة." if body.hours is not None else " في كل السجلات المخزنة."
        answer = f"هناك {count} من {label}{window} {ALERT_COUNT_NOTE['ar']}"
    else:
        label = "open alert record" if open_only else {"warning": "warning alert record",
                                                        "info": "info alert record"}.get(severity, "alert record")
        window = f" in the last {body.hours} hours." if body.hours is not None else " in the database (all time)."
        answer = (f"There is 1 {label}" if count == 1 else f"There are {count} {label}s") + f"{window} {ALERT_COUNT_NOTE['en']}"

    checked = [severity] if severity else []
    checked += ["open"] if open_only else []
    checked += [f"last {body.hours} hours" if body.hours is not None else "all time"]
    passed = _grounding_compute(True, rows=[{"n": count}])
    sources = [{"ref": "Q1", "text": "Alert records" + (f" ({', '.join(checked)})" if checked else "")
                                     + f" — {count} match{'' if count == 1 else 'es'}; can differ from the dashboard's alert tiles"}]
    return _reply(answer, lang, "DATABASE", passed, sources, hours=body.hours, extra={"count": count, "severity": severity, "open_only": open_only, "session_state": {"last_assets": []}})


def _incident_list(cur, body, lang):
    sql = """
        SELECT i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts,
               COALESCE(array_agg(a.alert_id ORDER BY a.first_ts), ARRAY[]::bigint[]) AS alert_ids
        FROM incidents i
        LEFT JOIN alerts a ON a.incident_id = i.incident_id
        WHERE i.status <> 'resolved'
        GROUP BY i.incident_id, i.severity, i.title, i.status, i.first_ts, i.last_ts
        ORDER BY CASE i.severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
                 i.first_ts DESC
        LIMIT 6
    """
    rows = _run_readonly_sql(cur, sql)
    passed = _grounding_compute(True, rows=rows)
    if not rows:
        text = "There are no open incidents in the database." if lang == "en" else "لا توجد حوادث مفتوحة في قاعدة البيانات."
        return _reply(text, lang, "FALLBACK", passed, sources=[{"ref": "F1", "text": "Incident records — 0 open incidents"}], extra={"count": 0})

    shown = ""
    if len(rows) == 6:   # LIMIT 6 may have cut the list: one cheap read-only count says by how much
        total = int(_run_readonly_sql(cur, "SELECT COUNT(*) AS n FROM incidents WHERE status <> %s", ("resolved",))[0]["n"])
        if total > 6:
            shown = f" (showing 6 of {total})" if lang == "en" else f" (عرض 6 من {total})"
    lines = [f"Open incidents, most severe first{shown}:" if lang == "en" else f"الحوادث المفتوحة، الأكثر خطورة أولاً{shown}:"]
    sources = []
    for idx, row in enumerate(rows, 1):
        alert_ids = row["alert_ids"] or []
        fact_ref = f"F{idx}"
        lines.append(f"- [{fact_ref}] {row['severity'].upper()}: {row['title']}")
        linked = ", ".join(str(a) for a in alert_ids) or "none"
        sources.append({"ref": fact_ref, "text": f"Incident {row['incident_id']} — {row['status']} from {row['first_ts']} to {row['last_ts']}; linked alerts: {linked}"})
    return _reply("\n".join(lines), lang, "FALLBACK", passed, sources, extra={"count": len(rows), "session_state": {"last_incident_id": rows[0]["incident_id"]}})


def _hvac_temp_higher_fallback(cur, body, lang):
    sql = """
        SELECT a.asset_id, a.name AS asset_name, l.name AS zone, st.code AS system,
               m.name AS metric_name, t.ts, t.value
        FROM telemetry_records t
        JOIN metric_types m ON m.metric_id = t.metric_id
        JOIN assets a ON a.asset_id = t.asset_id
        JOIN locations l ON l.location_id = a.location_id
        JOIN system_types st ON st.system_type_id = a.system_type_id
        WHERE st.code = 'HVAC' AND a.name ILIKE %s AND m.name = 'temperature'
        ORDER BY t.ts DESC, t.telemetry_id DESC
        LIMIT 1
    """
    temp_rows = _run_readonly_sql(cur, sql, ("%crac%",))
    alert_sql = """
        SELECT alert_id, severity, title, first_ts, last_ts, asset_id
        FROM alerts
        WHERE asset_id = %s AND rule_id = 'HVAC_HIGH_TEMP'
        ORDER BY detected_ts DESC
        LIMIT 1
    """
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
    if alert_cfg is None:
        return _reply("The configured HVAC temperature rule is unavailable, so I cannot validate a threshold." if lang == "en" else "قاعدة حد حرارة التكييف غير متاحة، لذلك لا أستطيع التحقق من الحد.",
                       lang, "FALLBACK", False,
                       sources=[{"ref": "F1", "text": f"Temperature readings for {latest['asset_name']} — latest {latest_temp:.2f}C at {latest['ts']}"}],
                       sufficient=False)
    threshold_key = "server_temp_warn" if latest["zone"] == "Server Room" else "hvac_temp_warn"
    threshold = float(alert_cfg.T[threshold_key])
    alert_rows = _run_readonly_sql(cur, alert_sql, (latest["asset_id"],))
    alert = alert_rows[0] if alert_rows else None
    high = latest_temp > threshold
    passed = _grounding_compute(True, rows=temp_rows)
    asset_name = latest["asset_name"]
    answer = (
        f"{asset_name} temperature is above its configured {threshold:g}C warning threshold: the latest reading was {latest_temp:.2f}C at {latest['ts']} [F1]."
        if high and lang == "en" else (
            f"{asset_name} temperature is not above its configured {threshold:g}C warning threshold: latest reading {latest_temp:.2f}C at {latest['ts']} [F1]."
            if not high and lang == "en" else (
                f"حرارة {asset_name} أعلى من حد التحذير المهيأ {threshold:g}C: آخر قراءة {latest_temp:.2f}C في {latest['ts']} [F1]."
                if high else f"حرارة {asset_name} ليست أعلى من حد التحذير المهيأ {threshold:g}C: آخر قراءة {latest_temp:.2f}C في {latest['ts']} [F1]."
            )
        )
    )
    if alert is not None and high:
        answer += (" The high-temperature alert was raised at " if lang == "en" else " وتم إنشاء تنبيه ارتفاع الحرارة في ") + f"{alert['first_ts']} [F2]."
    sources = [{"ref": "F1", "text": f"Temperature readings for {asset_name} — latest {latest_temp:.2f}C at {latest['ts']}; "
                                         f"configured warning threshold {threshold:g}C"}]
    if alert is not None:
        sources.append({"ref": "F2", "text": f"High-temperature alert for {asset_name} — {alert['title']}, first raised {alert['first_ts']}"})
    extra = {"count": 1, "asset_name": asset_name, "threshold": threshold,
             "session_state": {"last_alert_id": alert['alert_id'] if alert else None}}
    if alert is not None and alert['alert_id']:
        extra['alert_id'] = int(alert['alert_id'])
    return _reply(answer, lang, "FALLBACK", passed, sources, hours=body.hours, extra=extra)


class ChatIn(BaseModel):
    message: str = Field(..., min_length=2, max_length=1000)
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    hours: int | None = Field(default=None, ge=1, le=168)
    use_llm: bool | None = None
    history: list[dict[str, str]] = Field(default_factory=list)
    session_state: dict[str, Any] | None = Field(default=None)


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
# G-33: chat counts alert records (alerts table); the dashboard alert tiles count differently (KNOWN_ISSUES KI-024).
ALERT_COUNT_NOTE = {"en": "This count can differ from the dashboard's alert tiles.",
                    "ar": "قد يختلف هذا العدد عن بطاقات التنبيهات في لوحة المتابعة."}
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


def _operational_query(cur, text: str, lang: str, *, model_provider=None, use_llm=True,
                       building_code_override: str | None = None,
                       allowed_systems: list[str] | tuple[str, ...] | None = None,
                       analytics_use_case=None, authorization=None):
    """Route the two G1 questions through bounded tools and deterministic analytics."""
    from datetime import date, time
    from collections import Counter
    from app.services.analytics.canonical import execute_operational_analysis

    low = text.lower()
    door_intent = ("door" in low or "doors" in low or "باب" in low or "أبواب" in low) and any(
        word in low for word in ("open", "opened", "after", "8 pm", "20:00", "مساء", "فتح"))
    offline_intent = ("offline" in low or "غير متصل" in low or "انقطاع" in low) and any(
        word in low for word in ("device", "devices", "asset", "assets", "most", "highest", "incident",
                                 "frequency", "frequent", "أجهزة", "الأجهزة", "أكثر"))
    if not door_intent and not offline_intent:
        return None
    if allowed_systems is not None:
        eligible = {"ACCESS_CONTROL"} if door_intent else {"NETWORKING", "CCTV"}
        allowed_systems = [system for system in allowed_systems if system in eligible]
    if door_intent and offline_intent:
        message = ("Please ask about door openings or offline devices separately so I can choose the right analysis."
                   if lang == "en" else "من فضلك اسأل عن فتح الأبواب أو الأجهزة غير المتصلة كلٌّ على حدة لاختيار التحليل الصحيح.")
        return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    date_tokens = re.findall(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", text)
    after_local = time(20, 0)
    if door_intent:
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
            return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    from_model = False
    model_down = False
    start_date = end_date = None
    building_code = building_code_override
    if model_provider is not None and use_llm:
        try:
            prompt = (
                "Select exactly one supplied operational analytics tool for the user's request. "
                "Only use dates explicitly stated as YYYY-MM-DD; do not guess missing dates. "
                "Use only the supplied arguments that are directly supported by the request. "
                "Do not write SQL, calculate values, or call any other capability."
            )
            model_down = True                    # stays True only if the model call itself raises
            reply = model_provider.complete(
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                tools=OPERATIONAL_ANALYTICS_TOOLS, keep_alive="30m",
                options={"temperature": 0, "num_ctx": 4096, "num_predict": 120},
            )
            model_down = False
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
        except Exception as exc:
            # The bounded model path is optional; explicit-date deterministic routing remains available.
            model_error = type(exc).__name__
            start_date = end_date = None
            building_code = building_code_override
        if model_down:
            log.warning("chat model unavailable (%s); using the deterministic fallback", model_error)
            return _model_unavailable(_operational_query(
                cur, text, lang, use_llm=False, building_code_override=building_code_override,
                allowed_systems=allowed_systems, analytics_use_case=analytics_use_case,
                authorization=authorization), lang)

    if not from_model:
        date_tokens = re.findall(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", text)
        if len(date_tokens) < 2:
            message = ("Please include a start and end date in YYYY-MM-DD format so I can run this historical analysis."
                       if lang == "en" else "من فضلك أرسل تاريخ البداية والنهاية بصيغة YYYY-MM-DD لإجراء التحليل التاريخي.")
            return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
        try:
            start_date, end_date = date.fromisoformat(date_tokens[0]), date.fromisoformat(date_tokens[1])
        except ValueError as exc:
            return _reply(f"I cannot compute this query: {exc}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام. {AR_REASON_NOTE} {exc}.",
                          lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    try:
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if door_intent:
            if analytics_use_case is None:
                result = execute_operational_analysis(cur, "doors.after_hours", start_date, end_date,
                    building_code=building_code, after_local=after_local, systems=allowed_systems)
            else:
                result = analytics_use_case.execute("doors.after_hours", start_date, end_date,
                    building_code=building_code, after_local=after_local, systems=allowed_systems,
                    authorization=authorization, cursor=cur)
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
            if analytics_use_case is None:
                result = execute_operational_analysis(cur, "devices.offline_frequency", start_date, end_date,
                                                     building_code=building_code, systems=allowed_systems)
            else:
                result = analytics_use_case.execute("devices.offline_frequency", start_date, end_date,
                    building_code=building_code, systems=allowed_systems,
                    authorization=authorization, cursor=cur)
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
        return _reply(answer, lang, "DETERMINISTIC_ANALYTICS", True, source_rows,
                          sufficient=result.get("complete") is True, extra={"result": result,
                          "limitations": result["limitations"], "data_as_of": result["data_as_of"],
                          "tool_routing": "MODEL_TOOL" if from_model else "DETERMINISTIC_FALLBACK"})
    except ValueError as exc:
        reason = str(exc).rstrip(".")  # the message may already end with a full stop
        return _reply(f"I cannot compute this query: {reason}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام. {AR_REASON_NOTE} {reason}.",
                      lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
    except PermissionError as exc:
        message = "This analysis is not available for the selected account scope."
        return _reply(message if lang == "en" else "هذا التحليل غير متاح ضمن نطاق حسابك.",
                      lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)


def _safe_sql(sql_text: str) -> str:
    text = (sql_text or "").strip()
    if not text:
        raise ValueError("empty SQL")
    if ";" in text:
        raise ValueError("multiple statements are not allowed")
    if not re.match(r"^(with|select)\b", text, re.I):
        raise ValueError("only SELECT/WITH queries are allowed")
    upper = text.upper()
    blocked = [
        "DELETE ", "UPDATE ", "INSERT ", "DROP ", "ALTER ", "CREATE ", "TRUNCATE ",
        "GRANT ", "REVOKE ", "COMMIT ", "ROLLBACK ", "BEGIN ", "CALL ", "EXEC ", "MERGE ", "COPY ",
        " CREATE", " DROP", " UPDATE", " DELETE", " INSERT",
    ]
    if any(token in upper for token in blocked):
        raise ValueError("destructive SQL is not allowed")
    # enum values in the schema are lowercase; the model sometimes writes 'CRITICAL' / 'RESOLVED'
    text = re.sub(r"'(CRITICAL|WARNING|INFO|OPEN|ACKNOWLEDGED|RESOLVED)'",
                  lambda m: "'" + m.group(1).lower() + "'", text)
    if " LIMIT " not in upper:
        text = f"{text.rstrip(';')} LIMIT 200"
    return text


def _run_readonly_sql(cur, sql_text: str, params=None):
    sql_text = _safe_sql(sql_text)
    try:
        cur.execute("BEGIN")
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        cur.execute(sql_text, params or ())
        return cur.fetchall()
    except Exception:
        cur.connection.rollback()
        raise


def _count_alerts(cur, *, severity=None, open_only=False, hours=None):
    sql = "SELECT COUNT(*) AS n FROM alerts WHERE 1 = 1"
    params = []
    if hours is not None:
        sql += " AND detected_ts >= NOW() - %s * interval '1 hour'"
        params.append(hours)
    if open_only:
        sql += " AND status <> %s"
        params.append("resolved")
    if severity is not None:
        sql += " AND severity = %s"
        params.append(severity)
    rows = _run_readonly_sql(cur, sql, tuple(params))
    return int(rows[0]["n"]) if rows else 0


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


def _alert_fix(cur, conn, body, lang, alert_id):
    if recs is None or da is None:
        return _reply(
            "I can only show evidence-matched playbook suggestions if the alert is still in the database." if lang == "en"
            else "أستطيع اقتراح إجراءات playbook المعتمدة فقط إذا كان التنبيه ما يزال موجوداً في قاعدة البيانات.",
            lang, "DATABASE", False, sufficient=False,
        )

    alert = da.get_alert(cur, alert_id)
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


def create_router(day2_connect, pipeline, inc, use_llm_default, db_errors=(), model_provider=None,
                  analytics_use_case=None):
    router = APIRouter(prefix="/chat", tags=["Chat"])

    @router.get("/questions", summary="Suggested questions for the widget")
    def questions(request: Request):
        # demo dates: replace before a customer install (G-35)
        suggested = [   # each one reaches a checked path (tests/unit/test_chat_step6.py)
            "Which doors opened after hours from 2026-11-01 to 2026-11-07?",
            "Which devices went offline most often from 2026-11-01 to 2026-11-07?",
            "How many open alerts are there?",
            "Are there any open incidents?",
            "Which cameras are offline right now?",
            "What is the temperature of CRAC Unit 1?",
        ]
        authz = getattr(request.state, "authorization", None)
        if authz is not None and not authz.is_unrestricted:
            # restricted chat answers only the two scoped tools (anything else is 403): offer only those in scope
            needs = ({"ACCESS_CONTROL"}, {"NETWORKING", "CCTV"})
            suggested = [q for q, need in zip(suggested, needs) if authz.has_all_systems or need & authz.system_codes]
        return {
            "questions": suggested,
            "extra": [],
            "intents": ["grounded_db_questions"],
        }

    @router.post("", summary="Ask the building a question")
    def chat(body: ChatIn, request: Request):
        text = body.message.strip()
        if not text:
            raise HTTPException(400, "message is required")
        low = text.lower()
        lang = _lang(text)
        history = body.history or []
        session_state = body.session_state or {}

        def run_operational(*args, **kwargs):
            # Production uses the Analytics API, which owns its database access.
            # Keep the legacy cursor implementation for standalone router users
            # that have not injected the API yet.
            try:
                if analytics_use_case is not None:
                    return _operational_query(None, *args, analytics_use_case=analytics_use_case, **kwargs)
                with day2_connect() as conn:
                    with conn.cursor() as cur:
                        return _operational_query(cur, *args, **kwargs)
            except db_errors as exc:  # noqa: F821
                log.warning("chat database error: %s", type(exc).__name__)
                raise HTTPException(503, "Database unavailable")

        authz = getattr(request.state, "authorization", None)
        requested_building = body.building_code
        if authz is not None and not requested_building and not authz.has_all_buildings:
            try:
                authorized_buildings = database_api.get_building_codes(authz.building_ids)
            except db_errors as exc:  # noqa: F821
                log.warning("chat database error: %s", type(exc).__name__)
                raise HTTPException(503, "Database unavailable")
            if len(authorized_buildings) == 1:
                requested_building = authorized_buildings[0]
            elif len(authorized_buildings) > 1:
                return _reply(
                    "Please choose one of your authorized buildings before I run this analysis."
                    if lang == "en" else "من فضلك اختر أحد المباني المصرح بها قبل تشغيل هذا التحليل.",
                    lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
        if authz is not None and not authz.is_unrestricted:
            scoped_systems = getattr(request.state, "rbac_systems", sorted(authz.system_codes))
            scoped_answer = run_operational(
                text, lang, model_provider=None, use_llm=False,
                building_code_override=requested_building, allowed_systems=scoped_systems,
                authorization=authz)
            if scoped_answer is None:
                raise HTTPException(403, detail={"code": "AUTH_SCOPE_REQUIRED",
                    "message": "This question is not supported by a safely scoped chat analysis."})
            return scoped_answer

        try:
            operational = run_operational(
                text, lang, model_provider=model_provider,
                use_llm=use_llm_default if body.use_llm is None else body.use_llm,
                building_code_override=body.building_code, authorization=authz)
            if operational is not None:
                return operational
            if body.building_code:  # the older helpers below cannot filter by building: refuse
                return _reply("The building filter is not supported for this question; ask without choosing a building."
                              if lang == "en" else "فلتر المبنى غير مدعوم لهذا السؤال؛ اسأل دون اختيار مبنى.",
                              lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
            with day2_connect() as conn:
                with conn.cursor() as cur:
                    # Legacy model-authored SQL is intentionally not a fallback. Unsupported
                    # questions continue through the deterministic handlers below and otherwise
                    # receive the existing unsupported response.

                    if "how many" in low or "كم" in low or "count" in low or "عدد" in low:
                        if "alert" in low or "تنبيه" in low or "إنذار" in low:
                            return _alert_count_answer(cur, body, lang, text)

                    if _looks_like_fix_question(low):
                        last_alert_id = _last_alert_id(session_state)
                        if last_alert_id is not None:
                            return _alert_fix(cur, conn, body, lang, last_alert_id)

                    if "camera" in low or "كاميرا" in low or "offline" in low or "غير متصلة" in low or "لا تعمل" in low:
                        camera_answer = _camera_question(cur, body, lang, low)
                        if camera_answer is not None:
                            return camera_answer

                    if "crac" in low and "temperature" in low and ("high" in low or "hot" in low or "ارتفاع" in low or "مرتفعة" in low):
                        return _hvac_temp_higher_fallback(cur, body, lang)

                    if "temperature" in low or "حرارة" in low or "temp" in low:
                        temp_answer = _metric_question(cur, body, lang, low)
                        if temp_answer is not None:
                            return temp_answer

                    if "humidity" in low or "رطوبة" in low:
                        humidity_answer = _humidity_question(cur, body, lang, low)
                        if humidity_answer is not None:
                            return humidity_answer

                    if "incident" in low or "الحوادث" in low or "حوادث" in low:
                        if any(word in low for word in _SYSTEM_WORDS):
                            return _out_of_scope(lang)      # the incident list cannot filter by system (G-30)
                        return _incident_list(cur, body, lang)

                    if "alert" in low or "تنبيه" in low or "إنذار" in low or "الرت" in low or "الالت" in low:
                        return _alert_count_answer(cur, body, lang, text)

                    return _out_of_scope(lang)
        except db_errors as exc:  # noqa: F821
            log.warning("chat database error: %s", type(exc).__name__)
            raise HTTPException(503, "Database unavailable")

    return router
