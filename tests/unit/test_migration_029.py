"""Migrations numbered 029 from both branches: file-convention checks, no database needed. SQL is not executed here."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE_DASHBOARDLAYOUTV2 = MIGRATIONS / "029_dashboard_layout_v2.sql"
SQL_DASHBOARDLAYOUTV2 = "\n".join(line for line in FILE_DASHBOARDLAYOUTV2.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))
FILE_DISCOVERYCLASSIFICATION = MIGRATIONS / "029_discovery_classification.sql"
TEXT_DISCOVERYCLASSIFICATION = FILE_DISCOVERYCLASSIFICATION.read_text(encoding="utf-8")
SQL_DISCOVERYCLASSIFICATION = "\n".join(line for line in TEXT_DISCOVERYCLASSIFICATION.splitlines() if not line.lstrip().startswith("--"))
TABLES_DISCOVERYCLASSIFICATION = ("discovery_class_runs", "discovery_proposals")


class Migration029DashboardLayoutV2(unittest.TestCase):
    def test_only_the_reviewed_pair_shares_the_number_and_029_follows_028(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(sorted(p.name for p in MIGRATIONS.glob("029_*.sql")),
                         ["029_dashboard_layout_v2.sql", "029_discovery_classification.sql"])   # reviewed pair, one per branch
        self.assertIn("028", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL_DASHBOARDLAYOUTV2.lstrip().startswith("BEGIN;") and SQL_DASHBOARDLAYOUTV2.rstrip().endswith("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE_DASHBOARDLAYOUTV2.stem}')", SQL_DASHBOARDLAYOUTV2)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL_DASHBOARDLAYOUTV2)

    def test_it_only_widens_the_dashboards_version_check_and_touches_no_data(self):
        self.assertIn("ck_dashboards_schema_version CHECK (schema_version IN (1, 2))", SQL_DASHBOARDLAYOUTV2)
        self.assertNotRegex(SQL_DASHBOARDLAYOUTV2, r"(?i)\b(TRUNCATE|DROP\s+TABLE|DELETE\s+FROM|UPDATE\s+\w+\s+SET)\b")
        self.assertNotRegex(SQL_DASHBOARDLAYOUTV2, r"(?i)\bdashboard_layouts\b")
        self.assertEqual(SQL_DASHBOARDLAYOUTV2.upper().count("ALTER TABLE"), 2)
        self.assertEqual(SQL_DASHBOARDLAYOUTV2.upper().count("DROP CONSTRAINT"), 1)


class Migration029DiscoveryClassification(unittest.TestCase):
    def test_only_the_reviewed_pair_shares_the_number_and_029_follows_028(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(sorted(p.name for p in MIGRATIONS.glob("029_*.sql")),
                         ["029_dashboard_layout_v2.sql", "029_discovery_classification.sql"])   # reviewed pair, one per branch
        self.assertIn("028", numbers)

    def test_apply_and_reapply_are_safe(self):
        self.assertTrue(SQL_DISCOVERYCLASSIFICATION.lstrip().startswith("BEGIN;") and SQL_DISCOVERYCLASSIFICATION.rstrip().endswith("COMMIT;"))
        for table in TABLES_DISCOVERYCLASSIFICATION:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", SQL_DISCOVERYCLASSIFICATION)
        self.assertEqual(len(re.findall(r"CREATE INDEX", SQL_DISCOVERYCLASSIFICATION)), len(re.findall(r"CREATE INDEX IF NOT EXISTS", SQL_DISCOVERYCLASSIFICATION)))
        self.assertIn(f"INSERT INTO schema_migrations(version) VALUES ('{FILE_DISCOVERYCLASSIFICATION.stem}')", SQL_DISCOVERYCLASSIFICATION)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL_DISCOVERYCLASSIFICATION)

    def test_it_is_additive(self):
        self.assertNotRegex(SQL_DISCOVERYCLASSIFICATION, r"(?i)\b(TRUNCATE|DROP|DELETE FROM|UPDATE|ALTER TABLE)\b")
        self.assertNotRegex(SQL_DISCOVERYCLASSIFICATION, r"(?i)REFERENCES\s+(assets|users|asset_external_ids)\b")   # no link into Core rows or identity

    def test_the_new_tables_are_in_the_schema_verifier(self):
        verifier = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for table in TABLES_DISCOVERYCLASSIFICATION:
            self.assertIn(f"('{table}')", verifier)

    def test_the_two_safety_nets_stay_in_the_table(self):
        self.assertRegex(SQL_DISCOVERYCLASSIFICATION, r"CHECK \(\(state IN \('approved','rejected'\)\) = \(decided_by IS NOT NULL AND decided_at IS NOT NULL\)\)")
        self.assertRegex(SQL_DISCOVERYCLASSIFICATION, r"CHECK \(NOT safety OR state <> 'auto_approved'\)")


if __name__ == "__main__":
    unittest.main()
