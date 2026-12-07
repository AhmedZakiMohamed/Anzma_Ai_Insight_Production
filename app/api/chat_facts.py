"""Fixed, verified answers for the six demo questions of the chat widget.

Every number comes from a SQL query (or from the same functions the dashboard uses), never from the language model,
so the chat and the dashboard always agree. "Now" is the latest stored record, exactly like the dashboard.
try_answer() returns a chat response dict, or None when the question is not one of the six (the normal chat
flow then continues).
"""
import logging

from app.config.reference_data import SYSTEM_CODES
from app.services import database_api

log = logging.getLogger("chat_facts")

NAMES = {"HVAC": "HVAC", "NETWORKING": "Network", "ACCESS_CONTROL": "Access control",
         "CCTV": "CCTV", "FIRE_ALARM": "Fire alarm"}
NAMES_AR = {"HVAC": "التكييف", "NETWORKING": "الشبكة", "ACCESS_CONTROL": "التحكم بالدخول",
            "CCTV": "الكاميرات", "FIRE_ALARM": "إنذار الحريق"}
MAX_HOURS = 168
# words that mean "tell me about this system" (checked after the six fixed questions)
SYSTEM_WORDS = {
    "ACCESS_CONTROL": ("access control", "access-control", "access", "اكسيس", "أكسيس", "الاكسيس", "كونترول",
                       "التحكم بالدخول", "التحكم في الدخول"),
    "HVAC": ("hvac", "تكييف", "التكييف"),
    "FIRE_ALARM": ("fire alarm", "fire", "حريق", "الحريق"),
    "NETWORKING": ("network", "الشبكة", "شبكة"),
    "CCTV": ("cctv",),
}


# ----------------------------------------------------------------------------------------------- helpers
def _has(low, *words):
    return any(w in low for w in words)


def _intent(low):
    if _has(low, "critical alerts", "critical alert", "critical fault count", "critical faults",
            "تنبيهات حرجة", "تنبيه حرج", "الأعطال الحرجة", "اعطال حرجة"):
        return "critical_alerts"
    if _has(low, "building status", "حالة المبنى", "حالة المبني", "وضع المبنى"):
        return "status"
    if _has(low, "cctv") and _has(low, "availab", "percent", "%", "توفر", "نسبة"):
        return "cctv"
    if (_has(low, "network") and _has(low, "issue", "problem", "fault", "down")) or \
            _has(low, "مشاكل الشبكة", "مشكلة الشبكة", "مشاكل في الشبكة"):
        return "system:NETWORKING"
    if _has(low, "repair priorit", "priorities", "أولويات", "اولويات"):
        return "repair"
    if _has(low, "energy", "power consumption", "consumption", "الطاقة", "استهلاك"):
        return "energy"
    if _has(low, "recent fault", "recent faults", "الأعطال", "اعطال", "أعطال"):
        return "faults"
    for code, words in SYSTEM_WORDS.items():
        if _has(low, *words):
            return "system:" + code
    return None


def _reply(answer, lang, sources, hours):
    return {"answer": answer, "language": lang, "source": "DATABASE", "grounding": {"passed": True},
            "sources": sources, "data_sufficient": True, "window": {"hours": hours},
            "session_state": {"last_assets": []}}


def _t(ts):
    return ts.strftime("%b %d, %H:%M UTC")


def _tr(lang, en, ar):
    return ar if lang == "ar" else en


def _label(code, lang):
    return (NAMES_AR if lang == "ar" else NAMES).get(code, code)


def _status_word(n, c, lang):
    if n == 0 or c["unknown"] == n:
        return _tr(lang, "Unknown", "غير معروف")
    if c["critical"]:
        return _tr(lang, "Critical", "حرج")
    if c["warning"] or c["no_data"] or c["unknown"]:
        return _tr(lang, "Warning", "تحذير")
    return _tr(lang, "Operational", "يعمل")


# ----------------------------------------------------------------------------------------------- answers

# fault event -> the event that clears it. Access-control events (door_forced, access_denied, ...) have no
# recovery event type in the schema, so they are point-in-time (historical) records, never "active".
PAIRS = (("hvac_fault", "hvac_recovered"), ("fire_alarm_triggered", "alarm_cleared"),
         ("link_down", "link_up"), ("camera_offline", "camera_online"))


def _condition_lines(rows, lang, with_system=True, limit=5):
    out = []
    for r in [x for x in rows if x["active"]][:limit]:
        who = f"{r['asset']} ({_label(r['system'], lang)})" if with_system else r["asset"]
        out.append(_tr(lang, f"  - ACTIVE: {who}: {r['fault']} since {_t(r['ts'])}",
                       f"  - نشط: {who}: {r['fault']} منذ {_t(r['ts'])}"))
    for r in [x for x in rows if not x["active"]][:limit]:
        who = f"{r['asset']} ({_label(r['system'], lang)})" if with_system else r["asset"]
        out.append(_tr(lang, f"  - RECOVERED: {who}: {r['fault']} cleared at {_t(r['ts'])}",
                       f"  - تعافى: {who}: {r['fault']} تم الحل في {_t(r['ts'])}"))
    return out


def _conditions(conn, end, code=None):
    """Legacy parity-tool seam; database reads stay inside the A_DB API."""
    return database_api.get_chat_conditions(end, code)


def _status(data, lang, hours):
    last = data["last"]
    lines, srcs = [_tr(lang, f"Building status (last {hours} h, until {_t(last)}):",
                       f"حالة المبنى (آخر {hours} ساعة حتى {_t(last)}):")], []
    for i, code in enumerate(SYSTEM_CODES, 1):
        n = data["systems"][code]["assets"]
        c = data["systems"][code]["counts"]
        word = _status_word(n, c, lang)
        detail = _tr(lang,
                     f"{n} assets: {c['normal']} ok, {c['warning']} warning, {c['critical']} critical, {c['no_data']} no data, {c['unknown']} unknown",
                     f"{n} أصول: {c['normal']} سليم، {c['warning']} تحذير، {c['critical']} حرج، {c['no_data']} بلا بيانات، {c['unknown']} غير معروف")
        lines.append(f"- {_label(code, lang)}: {word} ({detail}) [Q{i}]")
        srcs.append({"ref": f"Q{i}", "text": f"Dashboard status counts for {code}: {detail}"})
    inc = data["incidents"]
    q = len(SYSTEM_CODES) + 1
    lines.append(_tr(lang, f"- Open incidents: {inc['open_n']} ({inc['crit_n']} critical) [Q{q}]",
                     f"- الحوادث المفتوحة: {inc['open_n']} ({inc['crit_n']} حرجة) [Q{q}]"))
    srcs.append({"ref": f"Q{q}", "text": f"SELECT ... FROM incidents WHERE status <> 'resolved' -> {inc['open_n']} open, "
                                         f"{inc['crit_n']} critical"})
    conds = data["conditions"]
    if conds is not None:
        q += 1
        n_act = sum(1 for r in conds if r["active"])
        lines.append(_tr(lang, f"- Active faults now: {n_act}; recovered: {len(conds) - n_act} [Q{q}]",
                         f"- أعطال نشطة الآن: {n_act}؛ تعافت: {len(conds) - n_act} [Q{q}]"))
        lines += _condition_lines(conds, lang)
        lines.append(_tr(lang, "Note: the system status above reflects events inside the selected window; ACTIVE / "
                               "RECOVERED reflects the latest fault or recovery event of each asset.",
                         "ملاحظة: حالة الأنظمة أعلاه تعكس أحداث الفترة المحددة؛ نشط / تعافى يعكس آخر حدث عطل أو تعافٍ لكل أصل."))
        srcs.append({"ref": f"Q{q}", "text": "Latest fault/recovery event per asset (hvac_fault/hvac_recovered, "
                                             "fire_alarm_triggered/alarm_cleared, link_down/link_up, "
                                             f"camera_offline/camera_online) -> {len(conds)} asset conditions"})
    return "\n".join(lines), srcs


def _faults(data, lang, hours):
    rows, last = data["rows"], data["last"]
    if not rows:
        return (_tr(lang, f"No warning or critical events in the last {hours} h (until {_t(last)}) [Q1].",
                    f"لا توجد أحداث تحذير أو حرجة في آخر {hours} ساعة (حتى {_t(last)}) [Q1]."),
                [{"ref": "Q1", "text": "SELECT ... FROM event_records WHERE severity IN ('warning','critical') -> 0 rows"}])
    lines = [_tr(lang, f"Recent faults (last {hours} h, until {_t(last)}), newest first:",
                 f"آخر الأعطال (آخر {hours} ساعة حتى {_t(last)})، الأحدث أولًا:")]
    for r in rows:
        lines.append(f"- {_t(r['ts'])} · {r['severity'].upper()} · {r['state'].upper()} · {r['event_type']} · "
                     f"{r['asset']} ({_label(r['system'], lang)}, {r['zone']}) [Q1]")
    lines.append(_tr(lang, "State: ACTIVE = no recovery event after it; RECOVERED = a recovery event followed; "
                           "HISTORICAL = a point-in-time event with no recovery type (e.g. access events).",
                     "الحالة: نشط = لا يوجد حدث تعافٍ بعده؛ تعافى = تبعه حدث تعافٍ؛ تاريخي = حدث لحظي بلا نوع تعافٍ."))
    return "\n".join(lines), [{"ref": "Q1", "text": f"SELECT ... FROM event_records WHERE severity IN ('warning','critical') "
                                                   f"AND event type <> heartbeat -> {len(rows)} rows (max 8)"}]


def _cctv(data, lang, hours):
    rows = data["rows"]
    src = {"ref": "Q1", "text": "Cameras (CCTV assets): available = reporting telemetry/heartbeat in the window and "
                                "not last seen as camera_offline"}
    if not rows:
        return _tr(lang, "There are no CCTV cameras in the database, so availability cannot be calculated [Q1].",
                   "لا توجد كاميرات في قاعدة البيانات، لذلك لا يمكن حساب نسبة التوفر [Q1]."), [src]
    ok = [r for r in rows if r["reporting"] and not r["offline"]]
    bad = [r for r in rows if not (r["reporting"] and not r["offline"])]
    pct = round(100.0 * len(ok) / len(rows), 1)
    lines = [_tr(lang, f"CCTV availability: {pct}% ({len(ok)} of {len(rows)} cameras available, last {hours} h) [Q1]",
                 f"توفر الكاميرات: {pct}% ({len(ok)} من {len(rows)} كاميرات متاحة، آخر {hours} ساعة) [Q1]")]
    for r in bad:
        why = _tr(lang, "offline", "غير متصلة") if r["offline"] else _tr(lang, "no data in the window", "بلا بيانات في الفترة")
        lines.append(f"- {r['name']}: {why}")
    return "\n".join(lines), [src]


def _system(data, lang, hours, code):
    """Status report for one system: counts like the dashboard tile, events by type in the window, open incidents."""
    name = _label(code, lang)
    last = data["last"]
    n, c = data["assets"], data["counts"]
    ev, inc, conds = data["events"], data["incidents"], data["conditions"]
    lines = [_tr(lang, f"{name}: {_status_word(n, c, lang)} - {n} assets: {c['normal']} ok, {c['warning']} warning, "
                       f"{c['critical']} critical, {c['no_data']} no data, {c['unknown']} unknown (last {hours} h, until {_t(last)}) [Q1]",
                 f"{name}: {_status_word(n, c, lang)} - {n} أصول: {c['normal']} سليم، {c['warning']} تحذير، "
                 f"{c['critical']} حرج، {c['no_data']} بلا بيانات، {c['unknown']} غير معروف (آخر {hours} ساعة حتى {_t(last)}) [Q1]")]
    if ev:
        lines.append(_tr(lang, "Events in the window (excluding heartbeats):", "الأحداث في الفترة (بدون heartbeat):"))
        lines += [f"- {r['event_type']} · {r['severity']} · x{r['n']} · {_t(r['last_ts'])} [Q2]" for r in ev]
    else:
        lines.append(_tr(lang, f"No events other than heartbeats were recorded for {name} in the window [Q2].",
                         f"لم تُسجَّل أحداث (غير heartbeat) لـ {name} في الفترة [Q2]."))
    if code == "ACCESS_CONTROL":
        lines.append(_tr(lang, "Access events (door_forced, access_denied, ...) are point-in-time records with no "
                               "recovery event, so they are historical, not active.",
                         "أحداث الدخول (door_forced، access_denied، ...) أحداث لحظية بلا حدث تعافٍ، لذلك هي تاريخية وليست نشطة."))
    elif conds:
        n_act = sum(1 for r in conds if r["active"])
        lines.append(_tr(lang, f"Current condition: {n_act} active, {len(conds) - n_act} recovered [Q4]",
                         f"الحالة الحالية: {n_act} نشط، {len(conds) - n_act} تعافى [Q4]"))
        lines += _condition_lines(conds, lang, with_system=False)
    if inc:
        lines.append(_tr(lang, "Open incidents:", "الحوادث المفتوحة:"))
        lines += [f"- #{r['incident_id']} · {r['severity'].upper()} · {r['status']} · {r['title']} [Q3]" for r in inc]
    else:
        lines.append(_tr(lang, "No open incidents for this system [Q3].", "لا توجد حوادث مفتوحة لهذا النظام [Q3]."))
    return "\n".join(lines), [
        {"ref": "Q1", "text": f"Dashboard status counts for {code}"},
        {"ref": "Q2", "text": f"SELECT ... FROM event_records ({code}, not heartbeat) GROUP BY type, severity -> {len(ev)} rows"},
        {"ref": "Q3", "text": f"SELECT ... FROM incidents joined to alerts on {code} assets, not resolved -> {len(inc)} rows"},
        {"ref": "Q4", "text": f"Latest fault/recovery event per {code} asset -> {len(conds) if conds is not None else 'n/a'} rows"}]


def _repair(rows, lang):
    src = {"ref": "Q1", "text": "SELECT ... FROM incidents WHERE status <> 'resolved' ORDER BY severity, status, "
                                f"last_ts DESC -> {len(rows)} rows (max 6)"}
    if not rows:
        return _tr(lang, "There are no open incidents, so there is nothing to repair [Q1].",
                   "لا توجد حوادث مفتوحة، لذلك لا يوجد ما يحتاج إصلاحًا [Q1]."), [src]
    lines = [_tr(lang, "Repair priorities (open incidents, most severe first):",
                 "أولويات الإصلاح (الحوادث المفتوحة، الأخطر أولًا):")]
    for k, r in enumerate(rows, 1):
        lines.append(f"{k}. #{r['incident_id']} · {r['severity'].upper()} · {r['status']} · {r['title']} "
                     f"({r['zone']}, {_t(r['last_ts'])}) [Q1]")
    lines.append(_tr(lang, "Ask \"How do I fix this?\" after opening an incident to see evidence-matched playbook suggestions and their approval status.",
                     "يمكنك فتح حادث ثم سؤالي \"ازاي نصلح ده؟\" لعرض الإجراءات المعتمدة."))
    return "\n".join(lines), [src]


def _energy(data, lang, hours):
    src = {"ref": "Q1", "text": f"SELECT avg(value) FROM telemetry_records WHERE metric = power_kw -> current window "
                                f"{data['cur_n']} readings, previous window {data['prev_n']} readings"}
    if not data["cur_n"] or not data["prev_n"] or not data["prev_avg"]:
        return (_tr(lang, "There is not enough power data to compare two periods of "
                          f"{hours} h: only HVAC reports power (power_kw), and one of the periods has no readings [Q1].",
                    f"لا توجد بيانات طاقة كافية لمقارنة فترتين كل منهما {hours} ساعة: فقط التكييف يسجل القدرة "
                    "(power_kw) وإحدى الفترتين بلا قراءات [Q1]."), [src])
    cur, prev = float(data["cur_avg"]), float(data["prev_avg"])
    change = round((cur - prev) / prev * 100.0, 1)
    direction = _tr(lang, "up" if change > 0 else "down" if change < 0 else "unchanged",
                    "ارتفع" if change > 0 else "انخفض" if change < 0 else "لم يتغير")
    return (_tr(lang,
                f"Energy (HVAC power, the only system that reports power): average {cur:.2f} kW in the last {hours} h vs "
                f"{prev:.2f} kW in the {hours} h before - {direction} {abs(change)}% [Q1].",
                f"الطاقة (قدرة التكييف، النظام الوحيد الذي يسجلها): المتوسط {cur:.2f} كيلوواط في آخر {hours} ساعة مقابل "
                f"{prev:.2f} في الـ {hours} ساعة السابقة - {direction} {abs(change)}% [Q1]."), [src])


def _critical_alerts(data, lang, hours):
    """Format the critical-alert fact returned through A_DB."""
    count = data["critical_alerts"]
    start, end = data["start"], data["end"]
    src = {"ref": "Q1", "text": f"Dashboard KPI query: COUNT(event_records) WHERE severity='critical' "
                                  f"and {start.isoformat()} <= ts < {end.isoformat()} -> {count}"}
    return (_tr(lang,
                f"There are {count} critical alerts in the selected {hours}-hour window, counted from critical event records [Q1].",
                f"يوجد {count} تنبيهًا حرجًا في الفترة المحددة ({hours} ساعة)، محسوبًا من سجلات الأحداث الحرجة [Q1]."), [src])


HANDLERS = {"status": _status, "faults": _faults}


def try_answer(message_low, lang, hours=None):
    """Answer one of the six demo questions from SQL, or return None (caller continues the normal flow)."""
    kind = _intent(message_low)
    if kind is None:
        return None
    hours = hours if isinstance(hours, int) and 1 <= hours <= MAX_HOURS else 24
    if kind == "critical_alerts":
        try:
            data = database_api.get_chat_critical_alerts(hours)
            text, sources = _critical_alerts(data, lang, hours)
            return _reply(text, lang, sources, hours)
        except Exception:
            log.exception("chat_facts failed for intent %s", kind)
            return None
    if kind == "repair":
        try:
            rows = database_api.get_chat_repair_priorities()
            text, sources = _repair(rows, lang)
            return _reply(text, lang, sources, hours)
        except Exception:
            log.exception("chat_facts failed for intent %s", kind)
            return None
    if kind == "energy":
        try:
            data = database_api.get_chat_energy_comparison(hours)
            text, sources = _energy(data, lang, hours)
            return _reply(text, lang, sources, hours)
        except Exception:
            log.exception("chat_facts failed for intent %s", kind)
            return None
    if kind == "cctv":
        try:
            data = database_api.get_chat_cctv_status(hours)
            text, sources = _cctv(data, lang, hours)
            return _reply(text, lang, sources, hours)
        except Exception:
            log.exception("chat_facts failed for intent %s", kind)
            return None
    try:
        if kind == "status":
            data = database_api.get_chat_building_status(hours)
            text, sources = _status(data, lang, hours)
        elif kind == "faults":
            data = database_api.get_chat_recent_faults(hours)
            text, sources = _faults(data, lang, hours)
        elif kind.startswith("system:"):
            data = database_api.get_chat_system_status(hours, kind.split(":", 1)[1])
            text, sources = _system(data, lang, hours, kind.split(":", 1)[1])
        else:
            return None
        return _reply(text, lang, sources, hours)
    except Exception:                      # never break the chat: fall back to the normal flow
        log.exception("chat_facts failed for intent %s", kind)
        return None
