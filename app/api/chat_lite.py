"""
POST /chat, GET /chat/questions - the building assistant widget, answering from the unified schema.

The full six-tool router is not part of this change. This module answers the questions the Day 2 pipeline can answer
with evidence, and says so plainly for everything else:
  * CRAC / HVAC / temperature  -> detect(), then the grounded explanation + playbook recommendations of the latest
                                  HVAC_HIGH_TEMP alert (Ollama if available, deterministic fallback otherwise)
  * wrong / problem / incident / alert / status -> ranked list of the open incidents read from the database
  * anything else               -> a fixed message listing what is supported (source RULES)
The response uses the field names chat-widget.js reads (answer, language, source, grounding, sources, ...).
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from app.api import chat_facts
from pydantic import BaseModel, Field

try:
    from app.domain.ai import recommendations as recs
    from app.services import pipeline
    from app.adapters.database import db_adapter as da
    from app.domain.evidence import evidence
    from app.domain.evidence import validation as val
    from app.domain.alerts import alert_config as alert_cfg
except Exception:  # pragma: no cover - fallback if a submodule is unavailable in a minimal env
    import traceback
    traceback.print_exc()          # never hide a failed import: it silently disables the grounded HVAC answer
    recs = None
    pipeline = None
    da = None
    evidence = None
    val = None
    alert_cfg = None

def _grounding_compute(success: bool, *, rows=None, allow_empty=True):
    if not success:
        return False
    if rows is None:
        return True
    if isinstance(rows, list):
        return True if allow_empty or rows else False
    return bool(rows)


# ======================================================================================================
# LLM agent: model calls go through the injected provider contract.
# ======================================================================================================
AGENT_TOOLS = [
    {
        "name": "run_sql",
        "description": "Run ONE read-only PostgreSQL SELECT/WITH query on the building database and get the rows back.",
        "parameters": {"type": "object", "properties": {
            "sql": {"type": "string", "description": "A single SELECT or WITH query, no semicolon."}},
            "required": ["sql"]},
    },
    {
        "name": "explain_alert",
        "description": "Explain one alert (cause + playbook actions) using verified evidence.",
        "parameters": {"type": "object", "properties": {"alert_id": {"type": "integer"}}, "required": ["alert_id"]},
    },
]

# The first universal-platform slice uses only these typed operational tools.
# Keep this registry separate from the legacy SQL agent: model output selects a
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


_SCHEMA_TXT = None


def _schema_text():
    """Schema text for the system prompt, built once. The DB fallback schema is never cached."""
    global _SCHEMA_TXT
    if _SCHEMA_TXT:
        return _SCHEMA_TXT
    schema = get_schema()
    txt = "\n".join(f"{t}({', '.join(cols)})" for t, cols in schema.get("columns", {}).items())
    if _schema_snapshot():                # only cache when it came from the real database
        _SCHEMA_TXT = txt
    return txt


def _agent_system_prompt(hours=None):
    schema_txt = _schema_text()
    return (
        "You are the operations assistant of a smart-building monitoring platform. You talk with the operator "
        "like a helpful colleague: natural, short, direct. Reply ONLY in the user's language: Arabic or English. NEVER reply in Chinese or any other language, "
        "even for short or informal questions (Egyptian Arabic counts as Arabic).\n\n"
        "DATABASE (PostgreSQL, read-only). Tables and columns:\n" + schema_txt + "\n\n"
        "VALUES (always lowercase in SQL): alerts/incidents/event_records.severity IN ('info','warning','critical'); "
        "alerts/incidents.status IN ('open','acknowledged','resolved').\n"
        "DASHBOARD 'Critical alerts' = COUNT of event_records with severity='critical' in the selected window "
        "(NOT the alerts table). The alerts table holds grouped detections.\n\n"
        "RULES:\n"
        "1. For any question about the building's data (alerts, incidents, cameras, assets, temperatures, energy, "
        "network, risks, priorities) call run_sql. You may call it several times, e.g. look at a table first, then "
        "refine. Use ONLY the tables/columns listed above.\n"
        "2. Never invent numbers, names, times or statuses. Use only what the tool returned. If the data cannot "
        "answer, say so clearly and say what is missing.\n"
        "3. Questions about risks/problems: look at open alerts and incidents (severity critical > warning > info), "
        "group by asset or location, then explain in plain words and suggest what to check first.\n"
        "4. An offline camera is one whose latest camera_offline event is newer than its latest camera_online event.\n"
        "5. Follow-ups like 'summarize them' or 'ده' refer to the previous messages in this conversation.\n"
        "6. Greetings, general explanations or advice that need no data: answer directly without tools.\n"
        "7. If a query errors, read the error and retry with a corrected query.\n"
        "8. If the user says a number differs from the dashboard, run new queries (both event_records and alerts, "
        "same time window) before explaining. Never guess reasons.\n"
        f"Selected time window: {'last %s hours' % hours if hours else 'all data'}.\n"
        f"Current time (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}."
    )


def _numbers_grounded(answer, evidence_text, row_counts):
    """True if every number in the answer appears (rounding allowed) in the SQL results or is a row count / column total."""
    answer = re.sub(r"(?m)^\s*\d+[.)]\s", "", answer)          # ignore list numbering
    ev = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", evidence_text)] + [float(c) for c in row_counts]
    for token in re.findall(r"\d+(?:\.\d+)?", answer):
        val = float(token)
        tol = 0.5 * 10 ** -(len(token.split(".")[1]) if "." in token else 0) + 1e-9
        if not any(abs(val - e) <= tol for e in ev):
            return False
    return True


def _agent_answer(message, history, session_state, lang, cur, conn, body, pipeline=None, model_provider=None):
    """Let the local model answer by calling SQL tools in a loop. Returns None if the model is unavailable or
    gives up, so the caller can fall back to the rule-based answers."""
    if body.use_llm is False or model_provider is None:
        return None
    messages = [{"role": "system", "content": _agent_system_prompt(getattr(body, "hours", None))}]
    turns = list(history or [])[-4:]
    if turns and turns[-1].get("role") == "user" and (turns[-1].get("text") or "").strip() == message.strip():
        turns = turns[:-1]                                       # widget already put the current message in history
    for turn in turns:
        txt = (turn.get("text") or "").strip()
        if txt:
            messages.append({"role": "assistant" if turn.get("role") in ("bot", "assistant") else "user", "content": txt})
    messages.append({"role": "user", "content": message})

    sources, evidence, row_counts = [], [], []
    nudged = False
    lang_fixed = False
    try:
        for _ in range(5):                                       # max 5 tool rounds
            reply = model_provider.complete(
                messages=messages, tools=AGENT_TOOLS, keep_alive="30m",
                options={"temperature": 0.2, "num_ctx": 4096, "num_predict": 300},
            )
            print("[chat] prompt_tokens =", reply.prompt_tokens, flush=True)
            calls = [{"name": call.name, "arguments": call.arguments} for call in reply.tool_calls]
            msg = {"role": "assistant", "content": reply.content}
            if calls:
                msg["tool_calls"] = calls
            if not calls:
                answer = (reply.content or "").strip()
                if not answer:
                    return None
                # model wrote SQL as text instead of calling the tool -> ask once to run it properly
                if ("```sql" in answer or re.match(r"(?is)^\s*(select|with)\b", answer)) and not nudged:
                    nudged = True
                    messages.append(msg)
                    messages.append({"role": "user", "content":
                        "Do not write SQL in the reply. Call the run_sql tool with that query, "
                        "using only the tables and columns listed in the schema."})
                    continue
                if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", answer):   # Chinese/Japanese/Korean drift
                    if not lang_fixed:
                        lang_fixed = True
                        messages.append(msg)
                        messages.append({"role": "user", "content":
                            "Answer again in Arabic only." if lang == "ar" else "Answer again in English only."})
                        continue
                    return None
                passed = bool(evidence) and _numbers_grounded(answer, " ".join(evidence), row_counts)
                return _reply(answer, lang, "LLM", passed, sources, extra={"session_state": {"last_assets": []}})
            messages.append(msg)
            for call in calls:
                name, args = call.get("name"), call.get("arguments") or {}
                try:
                    if name == "run_sql":
                        rows = _run_readonly_sql(cur, args.get("sql", ""))
                        cur.connection.rollback()                # close the read-only transaction
                        data = [dict(r) for r in rows][:50]
                        result = json.dumps(data, default=str, ensure_ascii=False)
                        evidence.append(result)
                        row_counts.append(len(rows))
                        for col in (data[0] if data else {}):    # totals the model may compute (column sums)
                            vals = [r[col] for r in data if isinstance(r.get(col), (int, float)) and not isinstance(r.get(col), bool)]
                            if vals:
                                row_counts.append(sum(vals))
                        sources.append({"ref": f"Q{len(sources) + 1}", "text": f"{args.get('sql', '')}  ->  {len(rows)} rows"})
                    elif name == "explain_alert" and pipeline is not None:
                        result = json.dumps(pipeline.explain_alert(cur, int(args.get("alert_id")), use_llm=False, persist=False),
                                            default=str, ensure_ascii=False)
                        evidence.append(result)
                        sources.append({"ref": f"Q{len(sources) + 1}", "text": f"explain_alert({args.get('alert_id')})"})
                    else:
                        result = "ERROR: unknown or unavailable tool"
                except Exception as exc:                         # bad SQL etc. -> let the model see it and retry
                    try:
                        cur.connection.rollback()
                    except Exception:
                        pass
                    result = f"ERROR: {exc}. Use only these tables/columns:\n{_schema_text()}"
                messages.append({"role": "tool", "name": name, "content": result[:2500]})
        return None
    except Exception as exc:                                     # Ollama down / timeout / bad JSON
        print(f"[chat] LLM agent failed: {exc!r}", flush=True)
        return None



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
    location_name = _lookup_location_name(cur, needle) if asset_name is None else None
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
    rows = _run_readonly_sql(cur, sql)
    passed = _grounding_compute(True, rows=rows)
    if not rows:
        answer = "There are no offline cameras in the database right now." if lang == "en" else "لا توجد كاميرات غير متصلة في قاعدة البيانات الآن."
        return _reply(answer, lang, "DATABASE", passed, sources=[{"ref": "Q1", "text": f"verified in database: {sql}; result=0 rows"}], extra={"count": 0, "session_state": {"last_assets": []}})

    total = len(rows)
    names = ", ".join(r["asset_name"] for r in rows[:5])
    answer = (
        f"There are {total} offline cameras: {names}." if lang == "en" else f"يوجد {total} كاميرا غير متصلة: {names}."
    )
    sources = [{"ref": "Q1", "text": f"verified in database: {sql}; result={total} offline camera assets"}]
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
        return _reply(answer, lang, "DATABASE", True, sources=[{"ref": "Q1", "text": f"verified in database: no rows for {metric} for target='{target}'"}], extra={"count": 0, "metric": metric, "target": target})
    timestamp = row["ts"]
    value = float(row["value"])
    label = "humidity" if metric == "humidity" else "temperature"
    answer = (
        f"The latest {label} reading for {row['asset_name']} is {value:.2f} at {timestamp}." if lang == "en" else f"آخر قراءة {label} لـ {row['asset_name']} هي {value:.2f} في {timestamp}."
    )
    passed = _grounding_compute(True, rows=[row])
    return _reply(answer, lang, "DATABASE", passed, [{"ref": "Q1", "text": f"verified in database: latest {metric} for {row['asset_name']} = {value:.2f} at {timestamp}"}], extra={"count": 1, "metric": metric, "value": value, "ts": str(timestamp), "asset_name": row["asset_name"]})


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

    count = _count_alerts(cur, severity=severity, open_only=open_only, hours=body.hours)
    label = {
        "critical": "critical alerts" if lang == "en" else "تنبيهات حرجة",
        "warning": "warning alerts" if lang == "en" else "تنبيهات تحذيرية",
        "info": "info alerts" if lang == "en" else "تنبيهات معلومات",
    }.get(severity, "alerts" if lang == "en" else "تنبيهات")
    if open_only:
        label = "open alerts" if lang == "en" else "تنبيهات مفتوحة"

    if lang == "ar":
        answer = f"هناك {count} {label}"
        if body.hours is not None:
            answer += f" خلال آخر {body.hours} ساعة."
        else:
            answer += " في قاعدة البيانات."
    else:
        answer = f"There are {count} {label}"
        if body.hours is not None:
            answer += f" in the last {body.hours} hours."
        else:
            answer += " in the database."

    sql_text = "SELECT COUNT(*) FROM alerts WHERE 1=1"
    if body.hours is not None:
        sql_text += " AND detected_ts >= NOW() - %s * interval '1 hour'"
    if open_only:
        sql_text += " AND status <> 'resolved'"
    if severity is not None:
        sql_text += f" AND severity = '{severity}'"
    passed = _grounding_compute(True, rows=[{"n": count}])
    sources = [{"ref": "Q1", "text": f"verified in database: {sql_text}; result={count}"}]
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
        return _reply(text, lang, "FALLBACK", passed, sources=[{"ref": "F1", "text": "verified in database: SELECT COUNT(*) FROM incidents WHERE status <> 'resolved'; result=0"}], extra={"count": 0})

    lines = ["Open incidents, most severe first:" if lang == "en" else "الحوادث المفتوحة، الأكثر خطورة أولاً:"]
    sources = []
    for idx, row in enumerate(rows, 1):
        alert_ids = row["alert_ids"] or []
        fact_ref = f"F{idx}"
        lines.append(f"- [{fact_ref}] {row['severity'].upper()}: {row['title']}")
        sources.append({"ref": fact_ref, "text": f"verified in database: incident {row['incident_id']} | {row['status']} | {row['first_ts']} to {row['last_ts']} | alerts {alert_ids}"})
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
            sources=[{"ref": "F1", "text": f"verified in database: {sql}; result=0 rows"}],
            sufficient=False,
        )

    latest = temp_rows[0]
    latest_temp = float(latest["value"])
    if alert_cfg is None:
        return _reply("The configured HVAC temperature rule is unavailable, so I cannot validate a threshold." if lang == "en" else "قاعدة حد حرارة التكييف غير متاحة، لذلك لا أستطيع التحقق من الحد.",
                       lang, "FALLBACK", False,
                       sources=[{"ref": "F1", "text": f"verified in database: {sql}; latest reading={latest_temp} at {latest['ts']}"}],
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
        answer += (" The HVAC_HIGH_TEMP alert was raised at " if lang == "en" else " وتم إنشاء تنبيه HVAC_HIGH_TEMP في ") + f"{alert['first_ts']} [F2]."
    sources = [{"ref": "F1", "text": f"verified in database: {sql}; latest_temp={latest_temp:.2f}C at {latest['ts']}; "
                                         f"configured {threshold_key}={threshold:g}C from alert_config.T"}]
    if alert is not None:
        sources.append({"ref": "F2", "text": f"verified in database: {alert_sql}; title={alert['title']} | first_ts={alert['first_ts']}"})
    extra = {"count": 1, "asset_name": asset_name, "threshold": threshold,
             "session_state": {"last_alert_id": alert['alert_id'] if alert else None}}
    if alert is not None and alert['alert_id']:
        extra['alert_id'] = int(alert['alert_id'])
    return _reply(answer, lang, "FALLBACK", passed, sources, hours=body.hours, extra=extra)


def _explain_by_pipeline(cur, conn, alert_id, lang):
    if pipeline is None or not hasattr(pipeline, "explain_alert"):
        return _reply("The explanation tool is unavailable in this environment." if lang == "en" else "أداة الشرح غير متاحة في هذا البيئة.", lang, "FALLBACK", False, sources=[], sufficient=False)
    try:
        result = pipeline.explain_alert(cur, alert_id, use_llm=False, persist=False)
        extra = {"alert_id": int(alert_id), "session_state": {"last_alert_id": int(alert_id)}}
        sources = []
        for idx, item in enumerate(result.get("evidence") or [], 1):
            ref = f"F{idx}"
            sources.append({"ref": ref, "text": f"verified in database: {item.get('ref')} | {item.get('ts')} | {item.get('value')}"})
        if not sources:
            sources = [{"ref": "F1", "text": "verified in database: alert evidence rows"}]
        return _reply(result.get("answer") or ("I could not verify a grounded explanation for this alert." if lang == "en" else "لم أستطع التحقق من شرح موثوق لهذا التنبيه."), lang, "FALLBACK", bool(result.get("validation", {}).get("status") == "grounding_supported"), sources, extra=extra)
    except Exception:
        return _reply("I could not verify a grounded explanation for this alert." if lang == "en" else "لم أستطع التحقق من شرح موثوق لهذا التنبيه.", lang, "FALLBACK", False, sources=[{"ref": "F1", "text": "explain_alert failed"}], sufficient=False)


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


def _managed_chat_building_code(text: str, principal, requested: str | None) -> str | None:
    if requested:
        return requested
    grants = getattr(principal, "grants", ())
    granted_codes = {code for grant in grants for code in grant.building_codes if code != "*"}
    for code in sorted(granted_codes, key=len, reverse=True):
        if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(code)}(?![A-Za-z0-9_-])", text, re.IGNORECASE):
            return code
    explicit = re.search(r"\bbuilding(?:\s+code)?\s*[:=]?\s*([A-Za-z0-9][A-Za-z0-9_-]{0,63})", text, re.IGNORECASE)
    return explicit.group(1).upper() if explicit else None


def _operational_query(cur, text: str, lang: str, *, model_provider=None, use_llm=True,
                       analytics_use_case=None, principal=None, requested_building_code=None):
    """Route the two G1 questions through bounded tools and deterministic analytics."""
    from datetime import date, time
    from collections import Counter
    from app.services.analytics.use_case import AnalyticsAuthorizationError
    if analytics_use_case is None:
        raise RuntimeError("AnalyticsUseCase must be injected before operational analytics can run")

    def execute_analysis(analysis, start, end, **kwargs):
        return analytics_use_case.execute(analysis, start, end, principal=principal, cursor=cur, **kwargs)

    low = text.lower()
    door_intent = ("door" in low or "doors" in low or "باب" in low or "أبواب" in low) and any(
        word in low for word in ("open", "opened", "after", "8 pm", "20:00", "مساء", "فتح"))
    offline_intent = ("offline" in low or "غير متصل" in low or "انقطاع" in low) and any(
        word in low for word in ("device", "devices", "asset", "assets", "most", "highest", "incident",
                                 "frequency", "frequent", "أجهزة", "الأجهزة", "أكثر"))
    if not door_intent and not offline_intent:
        return None
    if door_intent and offline_intent:
        message = ("Please ask about door openings or offline devices separately so I can choose the right analysis."
                   if lang == "en" else "من فضلك اسأل عن فتح الأبواب أو الأجهزة غير المتصلة كلٌّ على حدة لاختيار التحليل الصحيح.")
        return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    if principal is not None:
        requested_building_code = _managed_chat_building_code(text, principal, requested_building_code)
        if not requested_building_code:
            message = ("Please include the building code you want me to analyze."
                       if lang == "en" else "من فضلك أرسل كود المبنى المطلوب تحليله.")
            return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False,
                          extra={"error_code": "BUILDING_SCOPE_REQUIRED"})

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
    start_date = end_date = None
    building_code = requested_building_code
    if model_provider is not None and use_llm:
        try:
            prompt = (
                "Select exactly one supplied operational analytics tool for the user's request. "
                "Only use dates explicitly stated as YYYY-MM-DD; do not guess missing dates. "
                "Use only the supplied arguments that are directly supported by the request. "
                "Do not write SQL, calculate values, or call any other capability."
            )
            reply = model_provider.complete(
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                tools=OPERATIONAL_ANALYTICS_TOOLS, keep_alive="30m",
                options={"temperature": 0, "num_ctx": 4096, "num_predict": 120},
            )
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
                    model_building_code = args.get("building_code")
                    if model_building_code is not None and (not isinstance(model_building_code, str) or not 1 <= len(model_building_code) <= 64):
                        raise ValueError("tool building_code is invalid")
                    if principal is None and requested_building_code is None:
                        building_code = model_building_code
                    from_model = True
        except Exception:
            # The bounded model path is optional; explicit-date deterministic routing remains available.
            start_date = end_date = None
            building_code = requested_building_code

    if not from_model:
        date_tokens = re.findall(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", text)
        if len(date_tokens) < 2:
            message = ("Please include a start and end date in YYYY-MM-DD format so I can run this historical analysis."
                       if lang == "en" else "من فضلك أرسل تاريخ البداية والنهاية بصيغة YYYY-MM-DD لإجراء التحليل التاريخي.")
            return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)
        try:
            start_date, end_date = date.fromisoformat(date_tokens[0]), date.fromisoformat(date_tokens[1])
        except ValueError as exc:
            return _reply(f"I cannot compute this query: {exc}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام: {exc}.",
                          lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)

    try:
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date")
        if door_intent:
            result = execute_analysis("doors.after_hours", start_date, end_date,
                building_code=building_code, after_local=after_local)
            counts = Counter((row["building_code"], row["asset_code"], row["door"]) for row in result["rows"])
            summary = "; ".join(f"{building}/{door}: {count}" for (building, _, door), count in sorted(counts.items())) or "no matching stored events"
            answer = (f"In the Core records currently available, I found {result['total_rows']} explicit door-open events "
                      f"at or after {after_local.isoformat(timespec='minutes')} local time from {start_date} through {end_date}. {summary}. "
                      "Upstream history completeness is unverified.")
            refs = [ev for row in result["rows"] for ev in row["evidence_refs"]]
        else:
            result = execute_analysis("devices.offline_frequency", start_date, end_date,
                                      building_code=building_code)
            rows = result["rows"]
            if rows:
                top = rows[0]["offline_incidents"]
                leaders = [row for row in rows if row["offline_incidents"] == top]
                summary = "; ".join(f"{row['device']} ({row['offline_incidents']})" for row in leaders)
                answer = (f"In the Core records currently available from {start_date} through {end_date}, "
                          f"the highest explicit offline-incident count is {top}: {summary}. "
                          "Repeated starts within an outage count once; upstream history completeness is unverified.")
            else:
                answer = (f"No explicit offline-start transitions were found in the Core records from {start_date} "
                          f"through {end_date}. Upstream history completeness is unverified.")
            refs = [ev for row in rows for ev in row["evidence_refs"]]
        missing_row_evidence = any(not row.get("evidence_refs") for row in result.get("rows", []))
        if result.get("status") not in {"COMPLETE", "PARTIAL"} or missing_row_evidence:
            reason = ("A result row is missing its source evidence references." if missing_row_evidence else
                      (result.get("limitations") or ["The available data cannot support this analysis."])[0])
            answer = (f"I cannot compute this analysis: {reason}" if lang == "en" else
                      f"لا أستطيع حساب هذا التحليل: {reason}")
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
    except AnalyticsAuthorizationError as exc:
        message = (str(exc) if lang == "en" else "لا تسمح صلاحياتك بهذا التحليل للمبنى المحدد.")
        return _reply(message, lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False,
                      extra={"error_code": exc.code})
    except ValueError as exc:
        return _reply(f"I cannot compute this query: {exc}." if lang == "en" else f"لا يمكنني حساب هذا الاستعلام: {exc}.",
                      lang, "DETERMINISTIC_ANALYTICS", False, sufficient=False)


_SCHEMA_ROWS = None


def _schema_snapshot():
    """Column list of the public schema. Cached only after a successful fetch, so a failed first
    connection is retried on the next request instead of being remembered forever."""
    global _SCHEMA_ROWS
    if _SCHEMA_ROWS:                      # already fetched successfully
        return _SCHEMA_ROWS
    rows = []
    try:
        from psycopg2 import connect
    except Exception:  # pragma: no cover
        return rows

    dsn = (
        f"host={os.getenv('PGHOST', 'localhost')} "
        f"port={os.getenv('PGPORT', '5432')} "
        f"dbname={os.getenv('PGDATABASE', 'anzma')} "
        f"user={os.getenv('PGUSER', 'postgres')} "
        f"password={os.getenv('PGPASSWORD', '')}"
    )
    try:
        conn = connect(dsn)
    except Exception:
        return rows
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position
                """
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    if rows:
        _SCHEMA_ROWS = rows               # cache only on success
    return rows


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


def get_schema():
    rows = _schema_snapshot()
    if not rows:
        return {
            "tables": [
                "assets", "locations", "system_types", "metric_types", "event_types",
                "telemetry_records", "event_records", "alerts", "incidents",
            ],
            "columns": {
                "assets": ["asset_id", "name", "asset_code", "system_type_id", "location_id"],
                "telemetry_records": ["telemetry_id", "asset_id", "ts", "metric_id", "value"],
                "event_records": ["event_id", "asset_id", "ts", "event_type_id", "severity", "details"],
                "alerts": ["alert_id", "rule_id", "severity", "status", "asset_id", "detected_ts", "incident_id"],
                "incidents": ["incident_id", "status", "severity", "first_ts", "last_ts"],
            },
        }
    by_table = {}
    for table_name, column_name, data_type in rows:
        by_table.setdefault(table_name, []).append({"column": column_name, "type": data_type})
    return {"tables": sorted(by_table), "columns": {k: [x["column"] for x in v] for k, v in sorted(by_table.items())}}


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
        state = "APPROVED" if item.get("status") == "approved" and item.get("approver") and item.get("approval_reference") else "PROVISIONAL"
        suffix = f" — {reason}" if reason else ""
        lines.append(f"- [Q{idx}] [{state}] {text}{suffix}")
        sources.append({"ref": f"Q{idx}", "text": f"{state} playbook suggestion: {text}; reason: {reason}; derived_by={item.get('derived_by', 'PLAYBOOK')}"})

    response = _reply("\n".join(lines), lang, "DATABASE", True, sources, hours=body.hours, extra={
        "alert_id": alert_id,
        "session_state": {"last_alert_id": alert_id},
    })
    return response


def create_router(day2_connect, pipeline, inc, use_llm_default, db_errors=(), model_provider=None,
                  analytics_use_case=None):
    router = APIRouter(prefix="/chat", tags=["Chat"])
    if analytics_use_case is None:
        from app.services.analytics.use_case import AnalyticsUseCase
        analytics_use_case = AnalyticsUseCase(day2_connect)

    @router.get("/questions", summary="Suggested questions for the widget")
    def questions(request: Request):
        if getattr(request.state, "principal", None) is not None:
            return {
                "questions": [
                    "Which doors opened after 20:00 in building BUILDING_CODE from YYYY-MM-DD to YYYY-MM-DD?",
                    "Which devices had the most offline incidents in building BUILDING_CODE from YYYY-MM-DD to YYYY-MM-DD?",
                ],
                "extra": [],
                "intents": ["scoped_operational_analytics"],
            }
        return {
            "questions": [
                "What is the current building status?",
                "What were the recent faults?",
                "What is the CCTV availability percentage?",
                "Are there any network issues?",
                "What are the repair priorities?",
                "How did energy consumption change?",
            ],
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

        principal = getattr(request.state, "principal", None)
        if principal is not None:
            # Managed-auth chat is limited to the two analytics actions whose
            # building/system scopes are enforced by the shared use case.
            try:
                operational = _operational_query(
                    None, text, lang, model_provider=model_provider,
                    use_llm=use_llm_default if body.use_llm is None else body.use_llm,
                    analytics_use_case=analytics_use_case, principal=principal,
                    requested_building_code=body.building_code)
            except db_errors as exc:
                raise HTTPException(503, "Analytics data is temporarily unavailable") from exc
            if operational is not None:
                return operational
            raise HTTPException(503, detail={"code": "AUTHZ_POLICY_INCOMPLETE",
                "message": "This chat operation is not yet available under managed role authorization."})

        try:
            with day2_connect() as conn:
                with conn.cursor() as cur:
                    fixed = chat_facts.try_answer(low, lang, getattr(body, "hours", None))
                    if fixed is not None:
                        return fixed
                    operational = _operational_query(
                        cur, text, lang, model_provider=model_provider,
                        use_llm=use_llm_default if body.use_llm is None else body.use_llm,
                        analytics_use_case=analytics_use_case, requested_building_code=body.building_code)
                    if operational is not None:
                        return operational
                    agent = _agent_answer(text, history, session_state, lang, cur, conn, body, pipeline,
                                          model_provider=model_provider)
                    if agent is not None:
                        return agent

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

                    if "incident" in low or "الحوادث" in low or "حوادث" in low or "wrong" in low or "problem" in low or "issue" in low or "مشكل" in low or "مشكلة" in low or "عطل" in low:
                        return _incident_list(cur, body, lang)

                    if "crac" in low and "temperature" in low and ("high" in low or "hot" in low or "ارتفاع" in low or "مرتفعة" in low):
                        return _hvac_temp_higher_fallback(cur, body, lang)

                    schema = get_schema()
                    tables = schema.get("tables", [])
                    if not tables:
                        raise HTTPException(503, "Database metadata is unavailable")

                    if "status" in low or "حالة" in low or "building" in low or "بناء" in low:
                        open_count = _count_alerts(cur, open_only=True)
                        total_alerts = _count_alerts(cur)
                        answer = (
                            f"Open alerts: {open_count}. Total alerts: {total_alerts}." if lang == "en" else f"التنبيهات المفتوحة: {open_count}. إجمالي التنبيهات: {total_alerts}."
                        )
                        return _reply(answer, lang, "DATABASE", True, [{"ref": "Q1", "text": f"SELECT count(*) FROM alerts ... open={open_count}, total={total_alerts}"}], extra={"count": total_alerts, "session_state": {"last_assets": []}})

                    if "alert" in low or "تنبيه" in low or "إنذار" in low or "fault" in low or "الرت" in low or "الالت" in low:
                        return _alert_count_answer(cur, body, lang, text)

                    if any(term in low for term in ["what", "who", "why", "where", "when", "how", "ماذا", "من", "لماذا", "أين", "متى", "كيف"]):
                        known = ", ".join(sorted(tables[:12]))
                        return _reply(
                            (
                                "I need one more detail to answer that accurately. I can query the building data in tables such as "
                                f"{known}. For example: assets, alerts, incidents, telemetry_records, event_records."
                            ) if lang == "en" else (
                                "أحتاج إلى تفاصيل إضافية للإجابة بدقة. أستطيع الاستعلام عن بيانات المبنى في جداول مثل "
                                f"{known}. على سبيل المثال: assets، alerts، incidents، telemetry_records، event_records."
                            ),
                            lang,
                            "FALLBACK",
                            False,
                            sufficient=False,
                            extra={"session_state": {"last_assets": []}},
                        )

                    return _reply(
                        "I can answer from the stored building data. Please ask for a specific asset, alert, incident, camera, or telemetry value."
                        if lang == "en" else "أستطيع الإجابة من بيانات المبنى المخزنة. اسأل عن أصل محدد أو تنبيه أو حادث أو كاميرا أو قيمة قياس محددة.",
                        lang,
                        "RULES",
                        False,
                        sufficient=False,
                        extra={"session_state": {"last_assets": []}},
                    )
        except db_errors as exc:  # noqa: F821
            raise HTTPException(503, f"Database unavailable: {exc}")

        return _reply(
            "I need one more detail to answer that accurately from the database." if lang == "en" else "أحتاج إلى تفاصيل إضافية للإجابة بدقة من قاعدة البيانات.",
            lang,
            "DATABASE",
            False,
            sufficient=False,
        )

    return router
