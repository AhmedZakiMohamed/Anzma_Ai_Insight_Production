#!/usr/bin/env python3
"""Task 5 - read-only parity comparison of the duplicated analytics paths.

Runs the same questions through every path that answers them and writes one comparison table:

    chat_facts (fixed answers)            app/api/chat_facts.py
    chat run_sql (reference queries)      app/api/chat_lite.py  (executed through the real _run_readonly_sql wrapper)
    chat_lite fixed helpers               _camera_question / _count_alerts
    typed tools                           doors.after_hours, devices.offline_frequency
    canonical facade                      app/services/analytics/canonical.py
    legacy service                        app/services/analytics/operational.py
    dashboard repository                  app/repositories/dashboard_core_pg.py

It NEVER writes to the database and NEVER deletes or edits a code path. Task 5 forbids removing any path before parity
is confirmed; retirement is a separate, human-approved step (see docs/TASK5_DUPLICATE_PATH_COMPARISON.md).

run_sql note: the production run_sql tool executes SQL written by the language model, so its answers are not
reproducible. This script executes REFERENCE queries (the SQL a model following the system prompt rules would write)
through the same wrapper, and also a "model-style" variant that anchors the window on now(), because the prompt gives
the model the wall-clock time. To audit real model behaviour, ask the questions through POST /chat (use_llm true) and
read the SQL in the response `sources[].text`.

Safety (docs/CHANGE_COORDINATION.md, "Database command safety rules"):
  * run it only against a DISPOSABLE database, from inside that Compose project's container;
  * it refuses to connect unless --confirm-disposable <DBNAME> equals PGDATABASE;
  * every session is forced read-only (PGOPTIONS default_transaction_read_only=on).

Usage:
  python scripts/task5_parity_compare.py --static-only
  python scripts/task5_parity_compare.py --confirm-disposable anzma_task5 --building MAIN-TOWER \
      --start 2026-11-01 --end 2026-11-07 --hours 168 \
      --oracle connectors/reference_rest/fixture/expectations.json --out docs/checkpoints/evidence-task5
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from collections import Counter
from datetime import date, datetime, time, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MATCH, DIFFERS, ERROR, VACUOUS = "MATCH", "DIFFERS", "ERROR", "VACUOUS"

# --------------------------------------------------------------------------------------------------------------
# Path register: every duplicated or overlapping path. Task 5 deletes NONE of them.
# tests/unit/test_task5_static_parity.py fails if a file or symbol listed here disappears.
# --------------------------------------------------------------------------------------------------------------
PATH_REGISTER = [
    {"id": "P1", "file": "app/api/chat_facts.py",
     "symbols": ["try_answer", "_intent", "_conditions", "_faults", "_cctv", "_status", "_system", "_repair",
                 "_energy", "_critical_alerts", "PAIRS"]},
    {"id": "P2", "file": "app/api/chat_lite.py",
     "symbols": ["AGENT_TOOLS", "_agent_system_prompt", "_agent_answer", "_safe_sql", "_run_readonly_sql",
                 "_camera_question", "_alert_count_answer", "_count_alerts", "_incident_list", "_lookup_asset_name",
                 "_lookup_location_name", "_metric_latest", "_hvac_temp_higher_fallback", "_operational_query"]},
    {"id": "P3", "file": "app/services/analytics/canonical.py",
     "symbols": ["execute_operational_analysis", "_legacy_result"]},
    {"id": "P4", "file": "app/api/analytics_api.py", "symbols": ["create_router"]},
    {"id": "P5", "file": "app/domain/tools/doors_after_hours.py",
     "symbols": ["run_doors_after_hours", "aggregate_events", "SQL_EVENTS"]},
    {"id": "P6", "file": "app/domain/tools/devices_offline_frequency.py",
     "symbols": ["run_devices_offline_frequency", "SQL_PERIOD_EVENTS", "SQL_LOOKBACK_EVENTS"]},
    {"id": "P7", "file": "app/domain/tools/maintenance_candidates.py", "symbols": ["run_maintenance_candidates"]},
    {"id": "P8", "file": "app/services/analytics/operational.py",
     "symbols": ["doors_after_hours", "offline_frequency", "_validate_building_timezones"]},
    {"id": "P9", "file": "app/repositories/dashboard_core_pg.py",
     "symbols": ["FAULT_RECOVERY_PAIRS", "open_readonly", "_data_extent", "_monitored_assets", "_asset_status_rows",
                 "_asset_status_counts", "_alert_counts", "get_dashboard_summary"]},
    {"id": "P10", "file": "app/api/frontend_api.py", "symbols": ["create_router", "_building_id"]},
    {"id": "P11", "file": "legacy/chat_api.py", "symbols": ["create_chat_router"]},
    {"id": "P12", "file": "legacy/chat_engine.py", "symbols": ["KEYWORDS"]},
    {"id": "P13", "file": "legacy/dashboard_api.py", "symbols": ["FAULT_TYPES", "OPENERS"]},
    {"id": "P14", "file": "app/domain/operations/integrity_rules.py", "symbols": ["CLOSERS"]},
    {"id": "P15", "file": "app/domain/operations/event_vocabulary.py", "symbols": ["VOCABULARY_TRANSLATION"]},
    {"id": "P16", "file": "db/migrations/004_chat_views.sql", "symbols": ["v_camera_status"]},
    {"id": "P17", "file": "db/migrations/014_event_catalogue_pairing.sql", "symbols": ["resolves_event_type_id"]},
    {"id": "P18", "file": "db/migrations/014_operational_analysis_events.sql", "symbols": ["offline_start", "offline_end"]},
]

# Questions that a typed tool should answer. chat_facts runs first in POST /chat, so any intent it returns for them
# shadows the typed tool. `intended` is what the question is really asking for.
ROUTING_PROBES = [
    ("How many times were doors opened after 8 pm between 2026-11-01 and 2026-11-07?", "doors.after_hours"),
    ("Which doors were accessed after 20:00 between 2026-11-01 and 2026-11-07?", "doors.after_hours"),
    ("Show access control door openings after 8 pm from 2026-11-01 to 2026-11-07", "doors.after_hours"),
    ("كم مرة فتح الباب بعد 8 مساء بين 2026-11-01 و 2026-11-07", "doors.after_hours"),
    ("اكسيس كونترول: الأبواب المفتوحة بعد 8 مساء بين 2026-11-01 و 2026-11-07", "doors.after_hours"),
    ("Which devices were offline most often between 2026-11-01 and 2026-11-07?", "devices.offline_frequency"),
    ("Which cameras were offline the most between 2026-11-01 and 2026-11-07?", "devices.offline_frequency"),
    ("Which network devices went offline the most from 2026-11-01 to 2026-11-07?", "devices.offline_frequency"),
    ("which switch had the most link down incidents between 2026-11-01 and 2026-11-07", "devices.offline_frequency"),
    ("أكثر الأجهزة انقطاعا بين 2026-11-01 و 2026-11-07", "devices.offline_frequency"),
]


# --------------------------------------------------------------------------------------------------------------
# Pure helpers (no database, no third-party imports) - unit-tested in tests/unit/test_task5_static_parity.py
# --------------------------------------------------------------------------------------------------------------
def jsonable(value):
    if isinstance(value, (set, frozenset)):
        return sorted((jsonable(v) for v in value), key=str)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if hasattr(value, "__float__") and not isinstance(value, (int, float, bool)):
        return float(value)
    return value


def _is_empty(value):
    return value is None or value == 0 or (isinstance(value, (dict, list, tuple, set, frozenset, str)) and len(value) == 0)


def compare(a_label, a, b_label, b, *, must_match=True, empty_ok=False):
    """Compare two plain values (numbers, dicts, sets, lists). Never raises.

    Two EMPTY values that are expected to match prove nothing (the dataset may simply lack the fixture), so they get
    verdict VACUOUS instead of MATCH. Pass empty_ok=True where "nothing found" is itself the expected answer.
    """
    detail = {}
    if a != b:
        if isinstance(a, dict) and isinstance(b, dict):
            detail = {"only_in_a": sorted((k for k in a if k not in b), key=str),
                      "only_in_b": sorted((k for k in b if k not in a), key=str),
                      "value_diffs": {str(k): [a[k], b[k]] for k in a if k in b and a[k] != b[k]}}
        elif isinstance(a, (set, frozenset)) and isinstance(b, (set, frozenset)):
            detail = {"only_in_a": sorted(a - b, key=str), "only_in_b": sorted(b - a, key=str)}
    return {"a": a_label, "b": b_label, "expected": "MATCH" if must_match else "MAY_DIFFER",
            "verdict": (DIFFERS if a != b else VACUOUS if (must_match and not empty_ok and _is_empty(a)) else MATCH),
            "detail": jsonable(detail),
            "a_value": jsonable(a), "b_value": jsonable(b)}


def overall(checks):
    """MATCH only when every required check matches with real data. VACUOUS = matched but empty (no evidence)."""
    required = [c for c in checks if c["expected"] == "MATCH"]
    if not required:
        return "INFORMATIONAL"
    if any(c["verdict"] == DIFFERS for c in required):
        return DIFFERS
    return VACUOUS if any(c["verdict"] == VACUOUS for c in required) else MATCH


def name_index(asset_rows):
    """name -> [asset_id,...] from rows with 'asset_id' and 'name'."""
    out = {}
    for row in asset_rows:
        out.setdefault(row["name"], []).append(row["asset_id"])
    return out


def resolve_names(names, index):
    """Map asset NAMES to asset_ids. Names that match zero or several assets are returned separately as ambiguous."""
    ids, ambiguous = set(), []
    for name in names:
        found = index.get(name, [])
        if len(found) == 1:
            ids.add(found[0])
        else:
            ambiguous.append({"name": name, "matching_asset_ids": found})
    return ids, ambiguous


def routing_shadow(probes, intent_fn):
    """For each probe, which chat_facts intent (if any) would answer it before the typed tool is consulted."""
    rows = []
    for question, intended in probes:
        intent = intent_fn(question.lower())
        rows.append({"question": question, "intended": intended, "chat_facts_intent": intent,
                     "shadowed_by_chat_facts": intent is not None})
    return rows


def check_register(register, root=ROOT):
    """Return a list of problems: a registered file or symbol that no longer exists (i.e. a deleted path)."""
    problems = []
    for entry in register:
        path = Path(root) / entry["file"]
        if not path.is_file():
            problems.append(f"{entry['id']}: file missing: {entry['file']}")
            continue
        text = path.read_text(encoding="utf-8")
        for symbol in entry["symbols"]:
            if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])", text):
                problems.append(f"{entry['id']}: symbol {symbol!r} missing from {entry['file']}")
    return problems


def render_markdown(results, meta):
    lines = ["# Task 5 parity run", "",
             f"- generated_at_utc: {meta['generated_at_utc']}",
             f"- target: {meta.get('target', 'n/a (static only)')}",
             f"- parameters: {json.dumps(meta.get('parameters', {}), ensure_ascii=False)}", "",
             "| ID | Comparison | Paths | Expected | Verdict | Detail |", "|---|---|---|---|---|---|"]
    for res in results:
        if res.get("error"):
            lines.append(f"| {res['id']} | {res['title']} | - | - | ERROR | {res['error'][:140]} |")
            continue
        for chk in res["checks"]:
            detail = json.dumps(chk["detail"], ensure_ascii=False) if chk["detail"] else ""
            lines.append(f"| {res['id']} | {res['title']} | {chk['a']} vs {chk['b']} | {chk['expected']} | "
                         f"{chk['verdict']} | {detail[:160]} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------------------
# Collectors (need PostgreSQL + the application's dependencies). Each returns a result dict and may raise.
# --------------------------------------------------------------------------------------------------------------
def _qry(ctx, sql, params=None):
    if params:
        ctx.cur.execute(sql, params)
    else:
        ctx.cur.execute(sql)              # no params: a literal % in the SQL stays literal
    return [dict(r) for r in ctx.cur.fetchall()]


def _run_sql(ctx, sql):
    """Execute through the production run_sql wrapper (SELECT/WITH only, LIMIT 200 appended, read-only txn)."""
    from app.api import chat_lite
    try:
        return [dict(r) for r in chat_lite._run_readonly_sql(ctx.cur, sql)]
    finally:
        ctx.conn.rollback()


def _names(ctx):
    if ctx.name_idx is None:
        ctx.name_idx = name_index(_qry(ctx, "SELECT asset_id, name FROM assets"))
    return ctx.name_idx


def c1_critical_alerts(ctx):
    from app.api import chat_facts, chat_lite
    from app.repositories import dashboard_core_pg as core
    hours = ctx.hours
    with core.open_readonly() as conn:
        start, end_x, last = chat_facts._window(conn, hours)
        dash = core._alert_counts(conn, {"system": None, "building": None, "start": start, "end": end_x})["critical_alerts"]
        summary = core.get_dashboard_summary(conn, start_time=core.format_ts(start),
                                             end_time=core.format_ts(end_x))["kpis"]["critical_alerts"]["value"]
    reply = chat_facts.try_answer("critical alerts", "en", hours) or {}
    found = re.search(r"There are (\d+) critical alerts", reply.get("answer", ""))
    chat_n = int(found.group(1)) if found else None
    ref = int(_run_sql(ctx, "SELECT count(*) AS n FROM event_records WHERE severity = 'critical' "
                            f"AND ts >= '{start.isoformat()}' AND ts < '{end_x.isoformat()}'")[0]["n"])
    wall = int(_run_sql(ctx, "SELECT count(*) AS n FROM event_records WHERE severity = 'critical' "
                             f"AND ts >= now() - interval '{hours} hours'")[0]["n"])
    alerts_tbl = chat_lite._count_alerts(ctx.cur, severity="critical", hours=hours)
    ctx.conn.rollback()
    checks = [compare("dashboard._alert_counts", dash, "chat_facts", chat_n),
              compare("dashboard._alert_counts", dash, "dashboard.get_dashboard_summary", summary),
              compare("dashboard._alert_counts", dash, "run_sql reference (event_records, fixed window)", ref),
              compare("dashboard._alert_counts", dash, "run_sql model-style (event_records, now()-interval)", wall,
                      must_match=False),
              compare("dashboard._alert_counts", dash, "chat_lite._count_alerts (alerts table, now()-interval)",
                      alerts_tbl, must_match=False)]
    return {"id": "C1", "title": f"Critical alerts, last {hours} h", "checks": checks,
            "window": {"start": start, "end_exclusive": end_x, "latest_record": last}}


def c2_status_counts(ctx):
    from app.api import chat_facts
    from app.config.reference_data import SYSTEM_CODES
    from app.repositories import dashboard_core_pg as core
    label_to_code = {v: k for k, v in chat_facts.NAMES.items()}
    with core.open_readonly() as conn:
        start, end_x, _ = chat_facts._window(conn, ctx.hours)
        dash = {}
        for code in SYSTEM_CODES:
            params = {"system": code, "building": None, "start": start, "end": end_x}
            c = core._asset_status_counts(conn, params)
            dash[code] = [core._monitored_assets(conn, params), c["normal"], c["warning"], c["critical"],
                          c["no_data"], c["unknown"]]
    reply = chat_facts.try_answer("building status", "en", ctx.hours) or {}
    chat = {}
    pattern = re.compile(r"^- (?P<label>.+?): .+? \((?P<n>\d+) assets: (?P<ok>\d+) ok, (?P<w>\d+) warning, "
                         r"(?P<c>\d+) critical, (?P<nd>\d+) no data, (?P<u>\d+) unknown\)", re.M)
    for m in pattern.finditer(reply.get("answer", "")):
        code = label_to_code.get(m["label"], m["label"])
        chat[code] = [int(m[k]) for k in ("n", "ok", "w", "c", "nd", "u")]
    return {"id": "C2", "title": f"Status counts per system [assets, ok, warning, critical, no_data, unknown], last {ctx.hours} h",
            "checks": [compare("dashboard (_monitored_assets/_asset_status_counts)", dash, "chat_facts._status", chat)]}


_FAULT_SQL = """
WITH pairs(fault, recov) AS (VALUES {vals}),
latest AS (
    SELECT DISTINCT ON (er.asset_id, p.fault) er.asset_id, p.fault, et.name AS ev, er.severity, er.ts
      FROM event_records er
      JOIN event_types et ON et.event_type_id = er.event_type_id
      JOIN pairs p ON et.name IN (p.fault, p.recov)
     WHERE er.ts < %(end)s
     ORDER BY er.asset_id, p.fault, er.ts DESC, er.event_id DESC)
SELECT l.asset_id, l.fault, (l.ev = l.fault) AS active_raw,
       (l.ev = l.fault AND l.severity IN ('critical', 'warning') AND NOT EXISTS (
            SELECT 1 FROM alerts al
             WHERE al.asset_id = l.asset_id AND al.severity = l.severity AND al.status = 'resolved'
               AND l.ts BETWEEN al.first_ts AND al.last_ts)) AS active_dashboard
  FROM latest l"""


def c3_active_faults(ctx):
    from app.api import chat_facts
    from app.repositories import dashboard_core_pg as core
    with core.open_readonly() as conn:
        _, end_x, _ = chat_facts._window(conn, ctx.hours)
        rows = chat_facts._conditions(conn, end_x)
    if rows is None:
        raise RuntimeError("chat_facts._conditions failed (it returns None on a query error)")
    index = _names(ctx)
    chat, ambiguous = {}, []
    for row in rows:
        found = index.get(row["asset"], [])
        if len(found) != 1:
            ambiguous.append({"name": row["asset"], "matching_asset_ids": found})
            continue
        chat[f"{found[0]}:{row['fault']}"] = bool(row["active"])
    vals = ", ".join(f"('{f}', '{r}')" for f, r in chat_facts.PAIRS)          # constants only
    ref = _qry(ctx, _FAULT_SQL.format(vals=vals), {"end": end_x})
    ref_raw = {f"{r['asset_id']}:{r['fault']}": bool(r["active_raw"]) for r in ref}
    ref_dash = {f"{r['asset_id']}:{r['fault']}": bool(r["active_dashboard"]) for r in ref}
    chat_cmp = {k: v for k, v in chat.items()}
    ref_raw_cmp = {k: v for k, v in ref_raw.items() if k in chat or not ambiguous}
    ref_dash_cmp = {k: v for k, v in ref_dash.items() if k in chat or not ambiguous}
    return {"id": "C3", "title": "ACTIVE fault per (asset_id, fault type) at window end",
            "checks": [compare("chat_facts._conditions (names mapped to asset_id)", chat_cmp,
                               "reference: same pairs, event_id tie-break", ref_raw_cmp),
                       compare("chat_facts._conditions (names mapped to asset_id)", chat_cmp,
                               "reference: dashboard semantics (tie-break + resolved-alert retirement)", ref_dash_cmp)],
            "ambiguous_names": ambiguous}


_OFFLINE_NOW_SQL = """
SELECT l.asset_id, st.code AS system
  FROM (SELECT DISTINCT ON (er.asset_id) er.asset_id, et.name AS ev
          FROM event_records er JOIN event_types et ON et.event_type_id = er.event_type_id
         WHERE et.name IN ('camera_offline', 'camera_online') AND er.ts < %(end)s::timestamptz
         ORDER BY er.asset_id, er.ts DESC, er.event_id DESC) l
  JOIN assets a ON a.asset_id = l.asset_id
  JOIN system_types st ON st.system_type_id = a.system_type_id
 WHERE l.ev = 'camera_offline'"""


def c4_cctv_offline(ctx):
    from app.api import chat_facts, chat_lite
    from app.repositories import dashboard_core_pg as core
    with core.open_readonly() as conn:
        _, end_x, _ = chat_facts._window(conn, ctx.hours)
    text = (chat_facts.try_answer("cctv availability percentage", "en", ctx.hours) or {}).get("answer", "")
    found = re.search(r"CCTV availability: ([\d.]+)% \((\d+) of (\d+) cameras available", text)
    pct = {"percent": float(found.group(1)), "available": int(found.group(2)), "total": int(found.group(3))} if found else None
    facts_offline = re.findall(r"^- (.+?): offline$", text, re.M)
    index = _names(ctx)
    facts_ids, facts_amb = resolve_names(facts_offline, index)
    reply = chat_lite._camera_question(ctx.cur, SimpleNamespace(hours=ctx.hours, use_llm=False), "en", "offline cameras")
    ctx.conn.rollback()
    lite_names = ((reply or {}).get("session_state") or {}).get("last_assets", [])
    lite_ids, lite_amb = resolve_names(lite_names, index)
    ref_end = _qry(ctx, _OFFLINE_NOW_SQL, {"end": end_x.isoformat()})
    ref_all = _qry(ctx, _OFFLINE_NOW_SQL, {"end": "infinity"})
    ref_cctv_ids = {r["asset_id"] for r in ref_end if r["system"] == "CCTV"}
    ref_all_ids = {r["asset_id"] for r in ref_all}
    return {"id": "C4", "title": "Cameras currently offline (asset_id sets)",
            "checks": [compare("chat_facts._cctv offline list (names->asset_id)", facts_ids,
                               "reference: CCTV, latest event before window end", ref_cctv_ids),
                       compare("chat_lite._camera_question (names->asset_id)", lite_ids,
                               "reference: all assets, all time", ref_all_ids),
                       compare("chat_facts._cctv offline list", facts_ids, "chat_lite._camera_question", lite_ids,
                               must_match=False)],
            "chat_facts_availability": pct, "ambiguous_names": facts_amb + lite_amb}


def _oracle(ctx):
    if not ctx.oracle_path:
        return None
    return json.loads(Path(ctx.oracle_path).read_text(encoding="utf-8"))


def _external_to_code(ctx):
    out = {}
    for row in _qry(ctx, "SELECT aei.external_id, a.asset_code FROM asset_external_ids aei "
                         "JOIN assets a ON a.asset_id = aei.asset_id"):
        out.setdefault(row["external_id"], set()).add(row["asset_code"])
    return out


def c5_offline_frequency(ctx):
    from app.domain.tools.devices_offline_frequency import run_devices_offline_frequency
    from app.services.analytics import operational
    from app.services.analytics.canonical import execute_operational_analysis
    sd, ed = date.fromisoformat(ctx.start), date.fromisoformat(ctx.end)
    env = run_devices_offline_frequency(ctx.cur, building=ctx.building, start=ctx.start, end=ctx.end).to_dict()
    tool = {r["asset_code"]: r["outages_started_in_period"] for r in env["rows"] if r["outages_started_in_period"]}
    facade = {r["asset_code"]: r["offline_incidents"]
              for r in execute_operational_analysis(ctx.cur, "devices.offline_frequency", sd, ed,
                                                    building_code=ctx.building)["rows"]}
    legacy = {r["asset_code"]: r["offline_incidents"]
              for r in operational.offline_frequency(ctx.cur, sd, ed, building_code=ctx.building)["rows"]}
    checks = [compare("tool devices.offline_frequency", tool, "canonical facade", facade),
              compare("tool devices.offline_frequency", tool, "legacy operational.offline_frequency", legacy,
                      must_match=False)]
    oracle = _oracle(ctx)
    if oracle:
        ext = _external_to_code(ctx)
        expected = {}
        for item in oracle["offline_frequency"]["ranked_assets"]:
            codes = ext.get(item["asset_external_id"], set())
            key = next(iter(codes)) if len(codes) == 1 else f"ext:{item['asset_external_id']}"
            expected[key] = item["offline_incidents"]
        checks.append(compare("tool devices.offline_frequency", tool, "fixture oracle (expectations.json)", expected))
        checks.append(compare("legacy operational.offline_frequency", legacy, "fixture oracle (expectations.json)",
                              expected, must_match=False))
    return {"id": "C5", "title": f"Offline incidents per asset_code, {ctx.start}..{ctx.end}, {ctx.building}",
            "checks": checks, "tool_status": env["status"], "tool_limitation_codes": [x["code"] for x in env["limitations"]]}


def c6_doors_after_hours(ctx):
    from app.domain.tools.doors_after_hours import run_doors_after_hours
    from app.services.analytics import operational
    from app.services.analytics.canonical import execute_operational_analysis
    oracle = _oracle(ctx)
    after = (oracle or {}).get("period", {}).get("after_local", "20:00")
    after_t = time.fromisoformat(after)
    sd, ed = date.fromisoformat(ctx.start), date.fromisoformat(ctx.end)
    env = run_doors_after_hours(ctx.cur, building=ctx.building, start=ctx.start, end=ctx.end, after_local=after).to_dict()
    tool = {r["asset_code"]: r["opening_count"] for r in env["rows"]}
    facade = dict(Counter(r["asset_code"] for r in execute_operational_analysis(
        ctx.cur, "doors.after_hours", sd, ed, building_code=ctx.building, after_local=after_t)["rows"]))
    legacy = dict(Counter(r["asset_code"] for r in operational.doors_after_hours(
        ctx.cur, sd, ed, building_code=ctx.building, after_local=after_t)["rows"]))
    checks = [compare("tool doors.after_hours", tool, "canonical facade", facade),
              compare("tool doors.after_hours", tool, "legacy operational.doors_after_hours", legacy)]
    if oracle:
        ext = _external_to_code(ctx)
        expected = {}
        for external, count in oracle["doors_after_hours"]["door_counts"].items():
            codes = ext.get(external, set())
            expected[next(iter(codes)) if len(codes) == 1 else f"ext:{external}"] = count
        checks.append(compare("tool doors.after_hours", tool, "fixture oracle (expectations.json)", expected))
    return {"id": "C6", "title": f"Door openings after {after} per asset_code, {ctx.start}..{ctx.end}, {ctx.building}",
            "checks": checks, "tool_status": env["status"], "tool_limitation_codes": [x["code"] for x in env["limitations"]]}


def c7_identity_hazards(ctx):
    dup_assets = _qry(ctx, "SELECT name, array_agg(asset_id ORDER BY asset_id) AS asset_ids FROM assets "
                           "GROUP BY name HAVING count(*) > 1")
    dup_locations = _qry(ctx, "SELECT lower(name) AS name, array_agg(location_id ORDER BY location_id) AS location_ids "
                              "FROM locations GROUP BY lower(name) HAVING count(*) > 1")
    substring = _qry(ctx, "SELECT a.name AS needle, array_agg(DISTINCT b.name) AS also_matches FROM assets a "
                          "JOIN assets b ON b.asset_id <> a.asset_id AND position(lower(a.name) in lower(b.name)) > 0 "
                          "GROUP BY a.name")
    findings = {"duplicate_asset_names": dup_assets, "duplicate_location_names": dup_locations,
                "asset_names_that_are_substrings_of_other_names": substring}
    clean = {k: [] for k in findings}
    return {"id": "C7", "title": "Name-keyed lookups: ambiguity present in this dataset",
            "checks": [compare("name-keyed lookups (chat_lite._lookup_*, last_assets, chat_facts output)", clean,
                               "dataset (zero ambiguity expected for name use to be safe)", findings, empty_ok=True)]}


def c8_routing(ctx=None):
    from app.api import chat_facts
    rows = routing_shadow(ROUTING_PROBES, chat_facts._intent)
    shadowed = {r["question"]: r["chat_facts_intent"] for r in rows if r["shadowed_by_chat_facts"]}
    return {"id": "C8", "title": "Typed-tool questions answered first by chat_facts (routing precedence)",
            "checks": [compare("expected: none shadowed", {}, "observed chat_facts._intent hits", shadowed, empty_ok=True)],
            "probes": rows}


STATIC_COLLECTORS = [c8_routing]
DB_COLLECTORS = [c1_critical_alerts, c2_status_counts, c3_active_faults, c4_cctv_offline, c5_offline_frequency,
                 c6_doors_after_hours, c7_identity_hazards, c8_routing]


def run_collectors(collectors, ctx):
    results = []
    for fn in collectors:
        try:
            res = fn(ctx)
            res["overall"] = overall(res["checks"])
        except Exception as exc:                        # one failing check must not hide the others
            res = {"id": fn.__name__.split("_")[0].upper(), "title": fn.__name__, "checks": [],
                   "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()}
        results.append(res)
    return results


def _target_guard(confirm):
    db = os.getenv("PGDATABASE", "anzma")
    host, port = os.getenv("PGHOST", "localhost"), os.getenv("PGPORT", "5432")
    if confirm != db:
        raise SystemExit(f"Refusing to connect to {host}:{port}/{db}. Pass --confirm-disposable {db} ONLY after "
                         "verifying it is a disposable database (docs/CHANGE_COORDINATION.md, database safety rules).")
    os.environ["PGOPTIONS"] = (os.environ.get("PGOPTIONS", "") + " -c default_transaction_read_only=on").strip()
    return f"host={host} port={port} dbname={db} (read-only session)"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--static-only", action="store_true", help="no database: routing probe and path register only")
    ap.add_argument("--confirm-disposable", help="must equal PGDATABASE")
    ap.add_argument("--building", default="MAIN-TOWER")
    ap.add_argument("--start", default="2026-11-01")
    ap.add_argument("--end", default="2026-11-07")
    ap.add_argument("--hours", type=int, default=168)
    ap.add_argument("--oracle", help="fixture expectations.json (connectors/reference_rest/fixture/expectations.json)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "checkpoints" / "evidence-task5"))
    args = ap.parse_args(argv)

    problems = check_register(PATH_REGISTER)
    meta = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "register_problems": problems,
            "parameters": {k: v for k, v in vars(args).items() if k != "confirm_disposable"}}
    if problems:
        print("PATH REGISTER PROBLEMS (a registered path is missing - Task 5 forbids deleting paths):")
        print("\n".join(" - " + p for p in problems))
    ctx = SimpleNamespace(hours=args.hours, building=args.building, start=args.start, end=args.end,
                          oracle_path=args.oracle, name_idx=None, conn=None, cur=None)
    if args.static_only:
        results = run_collectors(STATIC_COLLECTORS, ctx)
    else:
        meta["target"] = _target_guard(args.confirm_disposable)
        import psycopg
        from psycopg.rows import dict_row
        conn = psycopg.connect(host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
                               dbname=os.getenv("PGDATABASE", "anzma"), user=os.getenv("PGUSER", "postgres"),
                               password=os.getenv("PGPASSWORD", ""), row_factory=dict_row, autocommit=True)
        ctx.conn, ctx.cur = conn, conn.cursor()
        conn.execute("SET TIME ZONE 'UTC'")
        try:
            results = run_collectors(DB_COLLECTORS, ctx)
        finally:
            conn.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": jsonable(meta), "results": jsonable(results)},
                                                 ensure_ascii=False, indent=2), encoding="utf-8")
    table = render_markdown(results, meta)
    (out / "comparison_table.md").write_text(table, encoding="utf-8")
    print(table)
    print(f"evidence written to {out}")
    failed = [r for r in results if r.get("error") or r.get("overall") in (DIFFERS, VACUOUS)]
    return 1 if (problems or failed) else 0


if __name__ == "__main__":
    sys.exit(main())
