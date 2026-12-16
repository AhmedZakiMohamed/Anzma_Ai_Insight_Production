"""Migration 025 (inventory snapshots): file-convention checks, no database needed.
apply_migrations.py does not write schema_migrations itself, so the file must record itself (like 024), or it re-runs on
every deploy and always shows pending. The behaviour proof is the integration suite on a disposable PostgreSQL."""
from __future__ import annotations

import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
FILE = MIGRATIONS / "025_inventory_snapshots.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))


class Migration025(unittest.TestCase):
    def test_numbering_is_unique_and_025_follows_024(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("025"), 1)
        self.assertIn("024", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('025_inventory_snapshots')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)
        self.assertLess(SQL.index("INSERT INTO schema_migrations"), SQL.rindex("COMMIT;"))  # recorded inside the transaction

    def test_the_recorded_version_is_the_file_name(self):
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)

    def test_the_schema_effect_is_unchanged(self):
        for name in ("inventory_snapshots", "inventory_snapshot_issues", "inventory_snapshot_assets",
                     "inventory_snapshot_points", "inventory_authority"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {name} (", SQL)
        self.assertIn("'ingest:inventory'", SQL)
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP TABLE)\b")


if __name__ == "__main__":
    unittest.main()
