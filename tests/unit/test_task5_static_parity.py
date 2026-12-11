"""Task 5 (duplicate-path comparison): checks that need no database.

1. NO PATH WAS DELETED: every file/symbol in scripts/task5_parity_compare.PATH_REGISTER still exists.
2. The pure comparison helpers used by the parity script behave as documented.
3. The static facts written in docs/TASK5_DUPLICATE_PATH_COMPARISON.md are still true. If one of these fails because
   the code was deliberately changed, update the document in the same change - do not just edit the assertion.

The runtime comparison on fixtures needs PostgreSQL and is NOT done here: see scripts/task5_parity_compare.py.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from scripts import task5_parity_compare as t5

ROOT = Path(__file__).resolve().parents[2]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class NoPathDeletedTests(unittest.TestCase):
    def test_every_registered_path_and_symbol_still_exists(self):
        self.assertEqual(t5.check_register(t5.PATH_REGISTER, ROOT), [],
                         "Task 5 forbids deleting a path before parity is confirmed")

    def test_register_detects_a_missing_symbol_and_file(self):
        problems = t5.check_register([{"id": "X1", "file": "app/api/chat_lite.py", "symbols": ["no_such_symbol_xyz"]},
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

    def test_markdown_contains_every_check_and_errors(self):
        res = [{"id": "C1", "title": "t", "checks": [t5.compare("a", 1, "b", 2)]},
               {"id": "C2", "title": "u", "checks": [], "error": "boom"}]
        md = t5.render_markdown(res, {"generated_at_utc": "now"})
        self.assertIn("| C1 | t | a vs b | MATCH | DIFFERS |", md)
        self.assertIn("| C2 | u | - | - | ERROR | boom |", md)


class DocumentedStaticFactsTests(unittest.TestCase):
    """Facts stated in docs/TASK5_DUPLICATE_PATH_COMPARISON.md section 3 (identity) and 5 (findings)."""

    def test_dashboard_sql_keys_on_asset_id_not_asset_names(self):
        text = read("app/boxes/db/impl/dashboard_core.py")
        self.assertNotRegex(text, r"(?i)ILIKE")
        self.assertNotRegex(text, r"a\.name\s*(=|IN)")
        self.assertIn("s.asset_id = er.asset_id", text)

    def test_chat_lite_still_has_the_documented_name_based_lookups(self):
        # step 16: chat_lite's logic is the Chat box; its fixed queries are the Analytics box's chat_reads
        text = read("app/boxes/chat/impl/answers.py") + read("app/boxes/analytics/impl/chat_reads.py")
        for marker in ("def _lookup_asset_name", "a.name ILIKE %s", '"last_assets": [r["asset_name"] for r in rows]'):
            self.assertIn(marker, text)

    def test_legacy_operational_service_has_no_production_importer(self):
        pattern = re.compile(r"(analytics|impl)\s+import\s+operational|analytics\.operational|from\s+\.\s*operational")
        importers = []
        for folder in ("app", "scripts", "connectors", "deploy"):
            for path in (ROOT / folder).rglob("*.py"):
                if path.name == "task5_parity_compare.py":
                    continue                                   # the comparison tool itself, not a production caller
                if "__pycache__" not in path.parts and pattern.search(path.read_text(encoding="utf-8")):
                    importers.append(str(path.relative_to(ROOT)))
        self.assertEqual(importers, [])
        tests = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("*.py")
                       if pattern.search(p.read_text(encoding="utf-8")) and p.name != Path(__file__).name)
        self.assertEqual(tests, ["tests/unit/test_reference_rest_g1.py"])

    def test_offline_vocabularies_are_disjoint(self):
        legacy = read("app/boxes/analytics/impl/operational.py")
        tool = read("app/boxes/analytics/impl/tools/devices_offline_frequency.py")
        self.assertIn("'offline_start'", legacy)
        self.assertNotIn("event_class", legacy)
        self.assertNotIn("'offline_start'", tool)
        self.assertIn("et.outage_class = 'AVAILABILITY'", tool)

    def test_generic_offline_events_stay_unclassified_in_the_catalogue(self):
        migration = read("db/migrations/014_event_catalogue_pairing.sql")
        self.assertNotIn("offline_start", migration)       # never given an event_class by the pairing migration

    def test_chat_route_orders_typed_tools_before_fixed_helpers(self):
        route = read("app/boxes/chat/impl/answers.py").split("def answer(body", 1)[1]   # step 16: the route logic
        # Scoped users go only through the typed analytics gate. In the deployment-wide path the typed
        # analytics router precedes the fixed read-only helpers (chat_facts and the SQL agent were removed in step 6).
        scoped_branch = route.index("if authz is not None and not authz.is_unrestricted")
        scoped_tool = route.index("scoped_answer = run_operational(", scoped_branch)
        deployment_tool = route.index("operational = run_operational(", scoped_tool)
        legacy_db = route.index("with analytics.chat_reads() as reads:", deployment_tool)
        self.assertLess(scoped_branch, scoped_tool)
        self.assertLess(deployment_tool, legacy_db)
        self.assertIn("_operational_query(*args, analytics=analytics", route)
        self.assertNotIn("chat_facts", read("app/boxes/chat/impl/answers.py"))
        self.assertNotIn("run_sql", read("app/boxes/chat/impl/answers.py"))

    def test_dashboard_data_uses_latest_record(self):
        self.assertIn("last - timedelta(hours=hours)", read("app/boxes/db/impl/stored_reads.py"))

    def test_alert_count_helpers_use_the_alerts_table_and_now(self):
        text = read("app/boxes/analytics/impl/chat_reads.py")   # step 16: moved out of chat
        count = text.split("def _count_alerts", 1)[1].split("class ChatReadsImpl", 1)[0]
        self.assertIn("FROM alerts", count)
        self.assertIn("NOW() - %s * interval '1 hour'", count)


if __name__ == "__main__":
    unittest.main()
