"""Migrations numbered 028 from both branches: file-convention checks, no database needed. SQL is not executed here."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE_DASHBOARDS = MIGRATIONS / "028_dashboards.sql"
TEXT_DASHBOARDS = FILE_DASHBOARDS.read_text(encoding="utf-8")
SQL_DASHBOARDS = "\n".join(line for line in TEXT_DASHBOARDS.splitlines() if not line.lstrip().startswith("--"))
FILE_INVENTORYRAWTREE = MIGRATIONS / "028_inventory_v12_raw_tree.sql"
SQL_INVENTORYRAWTREE = "\n".join(line for line in FILE_INVENTORYRAWTREE.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


class Migration028Dashboards(unittest.TestCase):
    def test_only_the_reviewed_pair_shares_the_number_and_028_follows_027(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(sorted(p.name for p in MIGRATIONS.glob("028_*.sql")),
                         ["028_dashboards.sql", "028_inventory_v12_raw_tree.sql"])   # reviewed pair, one per branch
        self.assertIn("027", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL_DASHBOARDS.lstrip().startswith("BEGIN;") and SQL_DASHBOARDS.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('028_dashboards')", SQL_DASHBOARDS)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL_DASHBOARDS)
        self.assertLess(SQL_DASHBOARDS.index("INSERT INTO schema_migrations"), SQL_DASHBOARDS.rindex("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE_DASHBOARDS.stem}')", SQL_DASHBOARDS)

    def test_it_is_additive_and_never_touches_the_legacy_table(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS dashboards (", SQL_DASHBOARDS)
        self.assertNotRegex(SQL_DASHBOARDS, r"(?i)\b(TRUNCATE|DROP\s+TABLE|DROP\s+INDEX|DROP\s+CONSTRAINT|DELETE\s+FROM)\b")
        self.assertNotRegex(SQL_DASHBOARDS, r"(?i)\b(UPDATE|ALTER\s+TABLE)\s+dashboard_layouts\b")
        # legacy table appears twice only: the foreign key to it and the copy's FROM clause (a read)
        self.assertEqual(SQL_DASHBOARDS.count("dashboard_layouts"), 2)

    def test_one_default_unique_name_and_single_copy_are_enforced_by_indexes(self):
        for fragment in ("uq_dashboards_owner_name", "lower(name)", "uq_dashboards_owner_default",
                         "WHERE is_default", "uq_dashboards_migrated_from", "ON CONFLICT DO NOTHING"):
            self.assertIn(fragment, SQL_DASHBOARDS)

    def test_only_user_rows_are_copied_role_defaults_stay_where_they_are(self):
        self.assertIn("WHERE dl.user_id IS NOT NULL", SQL_DASHBOARDS)

    def test_the_new_table_is_in_the_schema_verifier(self):
        verify = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for name in ("('dashboards')", "('uq_dashboards_owner_name')", "('uq_dashboards_owner_default')",
                     "('uq_dashboards_migrated_from')", "('idx_dashboards_owner_updated')", "('ck_dashboards_name')"):
            self.assertIn(name, verify)


class Migration028InventoryRawTree(unittest.TestCase):
    def test_only_the_reviewed_pair_shares_the_number_and_028_follows_027(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(sorted(p.name for p in MIGRATIONS.glob("028_*.sql")),
                         ["028_dashboards.sql", "028_inventory_v12_raw_tree.sql"])   # reviewed pair, one per branch
        self.assertIn("027", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL_INVENTORYRAWTREE.lstrip().startswith("BEGIN;") and SQL_INVENTORYRAWTREE.rstrip().endswith("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE_INVENTORYRAWTREE.stem}')", SQL_INVENTORYRAWTREE)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL_INVENTORYRAWTREE)
        self.assertLess(SQL_INVENTORYRAWTREE.index("INSERT INTO schema_migrations"), SQL_INVENTORYRAWTREE.rindex("COMMIT;"))

    def test_it_is_additive_and_rerunnable(self):
        self.assertIn("ADD COLUMN IF NOT EXISTS holds_points BOOLEAN;", SQL_INVENTORYRAWTREE)       # nullable: 1.1 assets stay NULL
        self.assertNotRegex(SQL_INVENTORYRAWTREE, r"(?i)\b(TRUNCATE|DELETE FROM|UPDATE|DROP TABLE|DROP COLUMN)\b")
        self.assertIn("LIKE '%contract_version%'", SQL_INVENTORYRAWTREE)                                            # drops only the version CHECK, to widen it
        self.assertIn("contract_version IN ('inventory/1.1','inventory/1.2')", SQL_INVENTORYRAWTREE)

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
