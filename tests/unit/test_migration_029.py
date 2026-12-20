"""Migration 029 (dashboard layout version 2): file-convention checks, no database needed.
The behaviour proof is tests/integration/test_dashboard_builder_api.py on a disposable PostgreSQL."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "029_dashboard_layout_v2.sql"
SQL = "\n".join(line for line in FILE.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


class Migration029(unittest.TestCase):
    def test_numbering_is_unique_and_029_follows_028(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("029"), 1)
        self.assertIn("028", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)

    def test_it_only_widens_the_dashboards_version_check_and_touches_no_data(self):
        self.assertIn("ck_dashboards_schema_version CHECK (schema_version IN (1, 2))", SQL)
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP\s+TABLE|DELETE\s+FROM|UPDATE\s+\w+\s+SET)\b")
        self.assertNotRegex(SQL, r"(?i)\bdashboard_layouts\b")
        self.assertEqual(SQL.upper().count("ALTER TABLE"), 2)
        self.assertEqual(SQL.upper().count("DROP CONSTRAINT"), 1)


if __name__ == "__main__":
    unittest.main()
