"""Migration 028 (inventory/1.2 raw tree): file-convention checks, no database. The SQL has NOT been executed by any test here."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "028_inventory_v12_raw_tree.sql"
SQL = "\n".join(line for line in FILE.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


class Migration028(unittest.TestCase):
    def test_numbering_is_unique_and_028_follows_027(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("028"), 1)
        self.assertIn("027", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)
        self.assertLess(SQL.index("INSERT INTO schema_migrations"), SQL.rindex("COMMIT;"))

    def test_it_is_additive_and_rerunnable(self):
        self.assertIn("ADD COLUMN IF NOT EXISTS holds_points BOOLEAN;", SQL)       # nullable: 1.1 assets stay NULL
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DELETE FROM|UPDATE|DROP TABLE|DROP COLUMN)\b")
        self.assertIn("LIKE '%contract_version%'", SQL)                                            # drops only the version CHECK, to widen it
        self.assertIn("contract_version IN ('inventory/1.1','inventory/1.2')", SQL)

    def test_the_constraint_name_is_the_one_migration_025_creates_and_the_verifier_knows_the_column(self):
        # 025 declares contract_version inline and unnamed; 028 finds it by its definition
        self.assertIn("contract_version   TEXT NOT NULL CHECK (contract_version = 'inventory/1.1')",
                      (MIGRATIONS / "025_inventory_snapshots.sql").read_text(encoding="utf-8"))
        self.assertIn("('inventory_snapshot_assets','holds_points')", (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8"))

    def test_the_db_box_writes_the_new_column_and_the_version(self):
        rows = (ROOT / "app" / "boxes" / "db" / "impl" / "inventory_rows.py").read_text(encoding="utf-8")
        self.assertIn("holds_points", rows)
        self.assertNotIn("'inventory/1.1'", rows)
        self.assertTrue(re.search(r"snap\.get\(\"contract_version\"", rows))


if __name__ == "__main__":
    unittest.main()
