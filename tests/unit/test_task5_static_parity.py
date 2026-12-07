"""Task 5 (duplicate-path comparison): checks that need no database.

1. NO PATH WAS DELETED: every file/symbol in scripts/task5_parity_compare.PATH_REGISTER still exists.
2. The pure comparison helpers used by the parity script behave as documented.
3. The static facts written in docs/TASK5_DUPLICATE_PATH_COMPARISON.md are still true. If one of these fails because
   the code was deliberately changed, update the document in the same change - do not just edit the assertion.

The runtime comparison on fixtures needs PostgreSQL and is NOT done here: see scripts/task5_parity_compare.py.
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from scripts import task5_parity_compare as t5

ROOT = Path(__file__).resolve().parents[2]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _literal_assignment(rel: str, name: str):
    for node in ast.parse(read(rel)).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {rel}")


def _import_chat_facts():
    """Import the real chat_facts. Only third-party modules missing from the host are stubbed (never app code)."""
    added = []
    if importlib.util.find_spec("psycopg") is None:
        psycopg, rows = types.ModuleType("psycopg"), types.ModuleType("psycopg.rows")
        psycopg.connect, rows.dict_row, psycopg.rows = None, None, rows
        sys.modules.setdefault("psycopg", psycopg)
        sys.modules.setdefault("psycopg.rows", rows)
        added += ["psycopg", "psycopg.rows"]
    if importlib.util.find_spec("dotenv") is None:
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *a, **k: None
        sys.modules.setdefault("dotenv", dotenv)
        added.append("dotenv")
    try:
        return importlib.import_module("app.api.chat_facts")
    finally:
        for name in added:
            sys.modules.pop(name, None)


class NoPathDeletedTests(unittest.TestCase):
    def test_every_registered_path_and_symbol_still_exists(self):
        self.assertEqual(t5.check_register(t5.PATH_REGISTER, ROOT), [],
                         "Task 5 forbids deleting a path before parity is confirmed")

    def test_register_detects_a_missing_symbol_and_file(self):
        problems = t5.check_register([{"id": "X1", "file": "app/api/chat_facts.py", "symbols": ["no_such_symbol_xyz"]},
                                      {"id": "X2", "file": "app/api/not_a_file.py", "symbols": []}], ROOT)
        self.assertEqual(len(problems), 2)

    def test_register_ids_are_unique(self):
        ids = [entry["id"] for entry in t5.PATH_REGISTER]
        self.assertEqual(len(ids), len(set(ids)))


class ComparisonHelperTests(unittest.TestCase):
    def test_scalar_match_and_difference(self):
        self.assertEqual(t5.compare("a", 3, "b", 3)["verdict"], t5.MATCH)
        res = t5.compare("a", 3, "b", 4, must_match=False)
        self.assertEqual((res["verdict"], res["expected"]), (t5.DIFFERS, "MAY_DIFFER"))

    def test_dict_difference_lists_keys_and_values(self):
        res = t5.compare("a", {"x": 1, "y": 2}, "b", {"y": 3, "z": 1})
        self.assertEqual(res["detail"], {"only_in_a": ["x"], "only_in_b": ["z"], "value_diffs": {"y": [2, 3]}})

    def test_set_difference(self):
        res = t5.compare("a", {1, 2}, "b", {2, 3})
        self.assertEqual(res["detail"], {"only_in_a": [1], "only_in_b": [3]})
        self.assertEqual(res["a_value"], [1, 2])          # sets are made JSON-serialisable

    def test_empty_with_empty_is_vacuous_not_a_match(self):
        for empty in ({}, [], set(), 0, None):
            self.assertEqual(t5.compare("a", empty, "b", empty)["verdict"], t5.VACUOUS, repr(empty))
        self.assertEqual(t5.compare("a", {}, "b", {}, empty_ok=True)["verdict"], t5.MATCH)
        self.assertEqual(t5.compare("a", {}, "b", {}, must_match=False)["verdict"], t5.MATCH)
        self.assertEqual(t5.compare("a", {"k": []}, "b", {"k": []})["verdict"], t5.MATCH)
        self.assertEqual(t5.overall([t5.compare("a", 1, "b", 1), t5.compare("a", {}, "b", {})]), t5.VACUOUS)
        self.assertEqual(t5.overall([t5.compare("a", {}, "b", {}), t5.compare("a", 1, "b", 2)]), t5.DIFFERS)

    def test_overall_ignores_informational_checks(self):
        ok = t5.compare("a", 1, "b", 1)
        info = t5.compare("a", 1, "c", 2, must_match=False)
        bad = t5.compare("a", 1, "d", 9)
        self.assertEqual(t5.overall([ok, info]), t5.MATCH)
        self.assertEqual(t5.overall([ok, info, bad]), t5.DIFFERS)
        self.assertEqual(t5.overall([info]), "INFORMATIONAL")

    def test_name_resolution_flags_ambiguous_and_unknown_names(self):
        index = t5.name_index([{"asset_id": 1, "name": "Cam A"}, {"asset_id": 2, "name": "Cam A"},
                               {"asset_id": 3, "name": "Cam B"}])
        ids, ambiguous = t5.resolve_names(["Cam A", "Cam B", "Ghost"], index)
        self.assertEqual(ids, {3})
        self.assertEqual({a["name"] for a in ambiguous}, {"Cam A", "Ghost"})

    def test_routing_shadow_uses_the_given_intent_function(self):
        rows = t5.routing_shadow([("Q one", "t1"), ("Q two", "t2")], lambda low: "x" if "one" in low else None)
        self.assertEqual([r["shadowed_by_chat_facts"] for r in rows], [True, False])

    def test_markdown_contains_every_check_and_errors(self):
        res = [{"id": "C1", "title": "t", "checks": [t5.compare("a", 1, "b", 2)]},
               {"id": "C2", "title": "u", "checks": [], "error": "boom"}]
        md = t5.render_markdown(res, {"generated_at_utc": "now"})
        self.assertIn("| C1 | t | a vs b | MATCH | DIFFERS |", md)
        self.assertIn("| C2 | u | - | - | ERROR | boom |", md)


class DocumentedStaticFactsTests(unittest.TestCase):
    """Facts stated in docs/TASK5_DUPLICATE_PATH_COMPARISON.md section 3 (identity) and 5 (findings)."""

    def test_dashboard_and_chat_facts_sql_key_on_asset_id_not_asset_names(self):
        for rel in ("app/repositories/dashboard_core_pg.py", "app/services/database_api.py"):
            text = read(rel)
            self.assertNotRegex(text, r"(?i)\bILIKE\b", rel)
            self.assertNotRegex(text, r"\ba\.name\s*(=|IN\b)", rel)
        self.assertIn("s.asset_id = er.asset_id", read("app/repositories/dashboard_core_pg.py"))
        self.assertIn("a.asset_id = er.asset_id", read("app/services/database_api.py"))

    def test_chat_lite_still_has_the_documented_name_based_lookups(self):
        text = read("app/api/chat_lite.py")
        for marker in ("def _lookup_asset_name", "a.name ILIKE %s", '"last_assets": [r["asset_name"] for r in rows]'):
            self.assertIn(marker, text)

    def test_chat_facts_returns_asset_names_not_ids_from_its_condition_query(self):
        self.assertIn("SELECT a.name AS asset, st.code AS system", read("app/services/database_api.py"))

    def test_fault_pair_lists_agree(self):
        facts = _literal_assignment("app/api/chat_facts.py", "PAIRS")
        dashboard_source = read("app/repositories/dashboard_core_pg.py")
        self.assertIn("from app.domain.analytics.equipment_health import FAULT_RECOVERY_PAIRS", dashboard_source)
        from app.domain.analytics.equipment_health import FAULT_RECOVERY_PAIRS
        self.assertEqual(tuple(facts), tuple(FAULT_RECOVERY_PAIRS))

    def test_critical_alerts_in_chat_facts_reuses_the_dashboard_function(self):
        facts = read("app/api/chat_facts.py")
        formatter = facts.split("def _critical_alerts", 1)[1].split("HANDLERS =", 1)[0]
        database = read("app/services/database_api.py")
        database_call = database.split("def get_chat_critical_alerts", 1)[1].split("@db_adapter.guard", 1)[0]
        self.assertIn("database_api.get_chat_critical_alerts(hours)", facts)
        self.assertIn("_alert_counts(", database_call)
        self.assertNotIn("core._alert_counts(", formatter)

    def test_critical_alert_chat_answer_does_not_open_repository_connection(self):
        chat_facts = _import_chat_facts()
        data = {"critical_alerts": 3, "start": datetime(2026, 11, 1),
                "end": datetime(2026, 11, 2), "last": datetime(2026, 11, 1, 23, 59)}
        with patch.object(chat_facts.database_api, "get_chat_critical_alerts", return_value=data), \
                patch.object(chat_facts.database_api.dashboard_core, "open_readonly",
                             side_effect=AssertionError("chat fact bypassed A_DB")):
            result = chat_facts.try_answer("critical alerts", "en", 24)
        self.assertIn("There are 3 critical alerts", result["answer"])
        self.assertEqual(result["window"], {"hours": 24})

    def test_repair_priority_chat_answer_does_not_open_repository_connection(self):
        chat_facts = _import_chat_facts()
        rows = [{"incident_id": 7, "title": "AHU temperature high", "severity": "critical",
                 "status": "open", "zone": "North", "last_ts": datetime(2026, 11, 3)}]
        with patch.object(chat_facts.database_api, "get_chat_repair_priorities", return_value=rows), \
                patch.object(chat_facts.database_api.dashboard_core, "open_readonly",
                             side_effect=AssertionError("chat fact bypassed A_DB")):
            result = chat_facts.try_answer("repair priorities", "en", 24)
        self.assertIn("AHU temperature high", result["answer"])
        self.assertEqual(result["window"], {"hours": 24})

    def test_repair_priority_query_is_outside_the_chat_feature(self):
        facts = read("app/api/chat_facts.py")
        formatter = facts.split("def _repair", 1)[1].split("def _energy", 1)[0]
        database = read("app/services/database_api.py")
        query_api = database.split("def get_chat_repair_priorities", 1)[1].split("@db_adapter.guard", 1)[0]
        self.assertIn("database_api.get_chat_repair_priorities()", facts)
        self.assertNotIn("conn.execute(", formatter)
        self.assertIn("SELECT i.incident_id", query_api)

    def test_energy_comparison_chat_answer_does_not_open_repository_connection(self):
        chat_facts = _import_chat_facts()
        data = {"cur_avg": 110.0, "cur_n": 5, "prev_avg": 100.0, "prev_n": 4,
                "start": datetime(2026, 11, 2), "end": datetime(2026, 11, 3),
                "previous_start": datetime(2026, 11, 1), "last": datetime(2026, 11, 3)}
        with patch.object(chat_facts.database_api, "get_chat_energy_comparison", return_value=data), \
                patch.object(chat_facts.database_api.dashboard_core, "open_readonly",
                             side_effect=AssertionError("chat fact bypassed A_DB")):
            result = chat_facts.try_answer("energy consumption", "en", 24)
        self.assertIn("up 10.0%", result["answer"])
        self.assertEqual(result["window"], {"hours": 24})

    def test_energy_comparison_query_is_outside_the_chat_feature(self):
        facts = read("app/api/chat_facts.py")
        formatter = facts.split("def _energy", 1)[1].split("HANDLERS =", 1)[0]
        database = read("app/services/database_api.py")
        query_api = database.split("def get_chat_energy_comparison", 1)[1].split("@db_adapter.guard", 1)[0]
        self.assertIn("database_api.get_chat_energy_comparison(hours)", facts)
        self.assertNotIn("conn.execute(", formatter)
        self.assertIn("SELECT avg(tr.value)", query_api)

    def test_cctv_chat_answer_does_not_open_repository_connection(self):
        chat_facts = _import_chat_facts()
        rows = [{"name": "Camera A", "reporting": True, "offline": False},
                {"name": "Camera B", "reporting": False, "offline": False}]
        data = {"rows": rows, "start": datetime(2026, 11, 2),
                "end": datetime(2026, 11, 3), "last": datetime(2026, 11, 3)}
        with patch.object(chat_facts.database_api, "get_chat_cctv_status", return_value=data), \
                patch.object(chat_facts.database_api.dashboard_core, "open_readonly",
                             side_effect=AssertionError("chat fact bypassed A_DB")):
            result = chat_facts.try_answer("what is the cctv availability percentage", "en", 24)
        self.assertIn("CCTV availability: 50.0%", result["answer"])
        self.assertIn("Camera B: no data", result["answer"])

    def test_cctv_query_is_outside_the_chat_feature(self):
        facts = read("app/api/chat_facts.py")
        formatter = facts.split("def _cctv", 1)[1].split("def _system", 1)[0]
        database = read("app/services/database_api.py")
        query_api = database.split("def get_chat_cctv_status", 1)[1].split("@db_adapter.guard", 1)[0]
        self.assertIn("database_api.get_chat_cctv_status(hours)", facts)
        self.assertNotIn("conn.execute(", formatter)
        self.assertIn("SELECT DISTINCT ON (er.asset_id)", query_api)

    def test_status_counts_in_chat_facts_reuse_the_dashboard_functions(self):
        text = read("app/services/database_api.py")
        self.assertGreaterEqual(text.count("dashboard_core._asset_status_counts("), 3)
        self.assertGreaterEqual(text.count("dashboard_core._monitored_assets("), 3)

    def test_legacy_operational_service_has_no_production_importer(self):
        pattern = re.compile(r"analytics\s+import\s+operational|analytics\.operational|from\s+\.\s*operational")
        importers = []
        for folder in ("app", "scripts", "connectors", "deploy"):
            for path in (ROOT / folder).rglob("*.py"):
                if path.name == "task5_parity_compare.py":
                    continue                                   # the comparison tool itself, not a production caller
                if "__pycache__" not in path.parts and pattern.search(path.read_text(encoding="utf-8")):
                    importers.append(str(path.relative_to(ROOT)))
        self.assertEqual(importers, [])
        tests = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").rglob("*.py")
                       if pattern.search(p.read_text(encoding="utf-8")) and p.name != Path(__file__).name)
        self.assertEqual(tests, ["tests/unit/test_reference_rest_g1.py"])

    def test_offline_vocabularies_are_disjoint(self):
        legacy = read("app/services/analytics/operational.py")
        tool = read("app/domain/tools/devices_offline_frequency.py")
        self.assertIn("'offline_start'", legacy)
        self.assertNotIn("event_class", legacy)
        self.assertNotIn("'offline_start'", tool)
        self.assertIn("et.outage_class = 'AVAILABILITY'", tool)

    def test_generic_offline_events_stay_unclassified_in_the_catalogue(self):
        migration = read("db/migrations/014_event_catalogue_pairing.sql")
        self.assertNotIn("offline_start", migration)       # never given an event_class by the pairing migration

    def test_chat_route_orders_facts_then_typed_tools_and_disables_legacy_assistant(self):
        route = read("app/api/chat_lite.py").split("def chat(body: ChatIn, request: Request)", 1)[1]
        # Scoped users go through the typed analytics gate before any general facts. In the
        # deployment-wide path, fixed deterministic facts precede the typed analytics router.
        scoped_branch = route.index("if authz is not None and (not authz.has_all_systems")
        scoped_tool = route.index("scoped_answer = run_operational(", scoped_branch)
        fixed_facts = route.index("fixed = chat_facts.try_answer(")
        deployment_tool = route.index("operational = run_operational(", fixed_facts)
        legacy_db = route.index("with day2_connect() as conn:", deployment_tool)
        self.assertLess(scoped_branch, scoped_tool)
        self.assertLess(scoped_tool, fixed_facts)
        self.assertLess(fixed_facts, deployment_tool)
        self.assertLess(deployment_tool, legacy_db)
        self.assertIn("_operational_query(None, *args, analytics_use_case=analytics_use_case", route)
        self.assertNotIn("_agent_answer(", route)
        agent = read("app/api/chat_lite.py").split("def _agent_answer", 1)[1].split("def _lookup_asset_name", 1)[0]
        self.assertNotIn('name == "run_sql"', agent)
        self.assertNotIn('"name": "run_sql"', read("app/api/chat_lite.py").split("AGENT_TOOLS = [", 1)[1].split("]", 1)[0])

    def test_model_prompt_forbids_sql_and_dashboard_data_uses_latest_record(self):
        text = read("app/api/chat_lite.py")
        prompt = text.split("def _agent_system_prompt", 1)[1].split("def _numbers_grounded", 1)[0]
        self.assertIn("Never write, request, or execute SQL", prompt)
        self.assertNotIn("run_sql", prompt)
        self.assertIn("last - timedelta(hours=hours)", read("app/services/database_api.py"))

    def test_alert_count_helpers_use_the_alerts_table_and_now(self):
        text = read("app/api/chat_lite.py")
        count = text.split("def _count_alerts", 1)[1].split("def _last_alert_id", 1)[0]
        self.assertIn("FROM alerts", count)
        self.assertIn("NOW() - %s * interval '1 hour'", count)

    def test_routing_precedence_probe_matches_the_document(self):
        chat_facts = _import_chat_facts()
        shadowed = {r["question"]: r["chat_facts_intent"]
                    for r in t5.routing_shadow(t5.ROUTING_PROBES, chat_facts._intent) if r["shadowed_by_chat_facts"]}
        self.assertEqual(shadowed, {
            "Which doors were accessed after 20:00 between 2026-11-01 and 2026-11-07?": "system:ACCESS_CONTROL",
            "Show access control door openings after 8 pm from 2026-11-01 to 2026-11-07": "system:ACCESS_CONTROL",
            "اكسيس كونترول: الأبواب المفتوحة بعد 8 مساء بين 2026-11-01 و 2026-11-07": "system:ACCESS_CONTROL",
            "Which network devices went offline the most from 2026-11-01 to 2026-11-07?": "system:NETWORKING",
        })


if __name__ == "__main__":
    unittest.main()
