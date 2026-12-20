"""Migration 028 (multiple dashboards): file-convention checks, no database needed.
The behaviour proof (legacy copy, idempotence, constraints) is tests/integration/test_dashboard_builder_api.py on a
disposable PostgreSQL."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "028_dashboards.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))


class Migration028(unittest.TestCase):
    def test_numbering_is_unique_and_028_follows_027(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("028"), 1)
        self.assertIn("027", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('028_dashboards')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)
        self.assertLess(SQL.index("INSERT INTO schema_migrations"), SQL.rindex("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)

    def test_it_is_additive_and_never_touches_the_legacy_table(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS dashboards (", SQL)
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP\s+TABLE|DROP\s+INDEX|DROP\s+CONSTRAINT|DELETE\s+FROM)\b")
        self.assertNotRegex(SQL, r"(?i)\b(UPDATE|ALTER\s+TABLE)\s+dashboard_layouts\b")
        # legacy table appears twice only: the foreign key to it and the copy's FROM clause (a read)
        self.assertEqual(SQL.count("dashboard_layouts"), 2)

    def test_one_default_unique_name_and_single_copy_are_enforced_by_indexes(self):
        for fragment in ("uq_dashboards_owner_name", "lower(name)", "uq_dashboards_owner_default",
                         "WHERE is_default", "uq_dashboards_migrated_from", "ON CONFLICT DO NOTHING"):
            self.assertIn(fragment, SQL)

    def test_only_user_rows_are_copied_role_defaults_stay_where_they_are(self):
        self.assertIn("WHERE dl.user_id IS NOT NULL", SQL)

    def test_the_new_table_is_in_the_schema_verifier(self):
        verify = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for name in ("('dashboards')", "('uq_dashboards_owner_name')", "('uq_dashboards_owner_default')",
                     "('uq_dashboards_migrated_from')", "('idx_dashboards_owner_updated')", "('ck_dashboards_name')"):
            self.assertIn(name, verify)


if __name__ == "__main__":
    unittest.main()
