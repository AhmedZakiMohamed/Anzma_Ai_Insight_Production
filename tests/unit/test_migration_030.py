"""Migration 030 (a safety proposal may be auto_approved): file-convention checks, no database. The SQL is not executed here."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
FILE = MIGRATIONS / "030_discovery_safety_auto_approved.sql"


def sql() -> str:
    return "\n".join(line for line in FILE.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


class Migration030(unittest.TestCase):
    def test_only_the_reviewed_pair_shares_the_number_and_030_follows_029(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(sorted(p.name for p in MIGRATIONS.glob("030_*.sql")),
                         ["030_dashboard_sharing.sql", "030_discovery_safety_auto_approved.sql"])   # reviewed pair, one per branch
        self.assertIn("029", numbers)

    def test_it_is_one_transaction_that_records_itself(self):
        self.assertTrue(sql().lstrip().startswith("BEGIN;") and sql().rstrip().endswith("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", sql())
        self.assertIn("ON CONFLICT (version) DO NOTHING", sql())

    def test_it_drops_only_the_safety_check_found_by_its_definition(self):
        self.assertIn("pg_get_constraintdef(oid) LIKE '%safety%auto_approved%'", sql())
        self.assertIn("conrelid = 'public.discovery_proposals'::regclass", sql())
        self.assertEqual(len(re.findall(r"DROP CONSTRAINT", sql())), 1)
        self.assertNotRegex(sql(), r"(?i)\b(TRUNCATE|DELETE FROM|UPDATE|DROP TABLE|DROP COLUMN|ADD CONSTRAINT)\b")
        self.assertNotIn("_check", sql())                                  # no guessed auto-generated name

    def test_a_missing_constraint_fails_loudly_unless_already_applied(self):
        self.assertIn("RAISE EXCEPTION", sql())
        self.assertIn(f"version = '{FILE.stem}'", sql())


# Numbers two files may share: already on a branch before the branches were merged (reviewed 2026-12-27). Never add a pair for new work.
REVIEWED_SHARED_NUMBERS = {
    "014": {"014_event_catalogue_pairing.sql", "014_operational_analysis_events.sql"},
    "028": {"028_dashboards.sql", "028_inventory_v12_raw_tree.sql"},
    "029": {"029_dashboard_layout_v2.sql", "029_discovery_classification.sql"},
    "030": {"030_dashboard_sharing.sql", "030_discovery_safety_auto_approved.sql"},
    "031": {"031_inventory_v13_labels.sql", "031_metric_catalogue_v2.sql"},
    "032": {"032_bms_connections.sql", "032_discovery_test_data.sql"},
}


class MigrationNumbering(unittest.TestCase):
    def test_no_other_migration_number_is_shared(self):
        files: dict[str, set[str]] = {}
        for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
            files.setdefault(p.name[:3], set()).add(p.name)
        for number, names in files.items():
            if len(names) > 1:
                self.assertLessEqual(names, REVIEWED_SHARED_NUMBERS.get(number, set()), number)


if __name__ == "__main__":
    unittest.main()
