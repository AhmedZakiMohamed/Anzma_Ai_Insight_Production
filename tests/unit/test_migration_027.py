"""Migration 027 (Discovery): file-convention checks, no database needed. The SQL has NOT been executed by any test; the DB box's
discovery SQL is only checked statically here (tables and columns it names exist in the migration, no UPDATE / DELETE)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from app.boxes.discovery.types import GAP_REASONS

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "027_discovery.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))
TABLES = ("discovery_runs", "discovery_raw_nodes", "discovery_tree_nodes", "discovery_audit")
ROWS = (ROOT / "app" / "boxes" / "db" / "impl" / "discovery_rows.py").read_text(encoding="utf-8")


class Migration027(unittest.TestCase):
    def test_numbering_is_unique_and_027_follows_026(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("027"), 1)
        self.assertIn("026", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('027_discovery')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)
        self.assertLess(SQL.index("INSERT INTO schema_migrations"), SQL.rindex("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)

    def test_it_is_additive_and_creates_the_four_tables(self):
        for table in TABLES:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", SQL)
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP|DELETE FROM|UPDATE|ALTER TABLE)\b")

    def test_gap_reasons_and_statuses_match_the_code(self):
        found = re.search(r"gap_reasons <@ ARRAY\[([^\]]*)\]", SQL).group(1)
        self.assertEqual(tuple(re.findall(r"'([a-z_]+)'", found)), GAP_REASONS)
        self.assertIn("status IN ('active','missing')", SQL)

    def test_the_new_tables_are_in_the_schema_verifier(self):
        verifier = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for table in TABLES:
            self.assertIn(f"('{table}')", verifier)

    def test_the_db_box_only_inserts_into_the_discovery_tables(self):
        self.assertNotRegex(ROWS, r"(?i)\b(UPDATE|DELETE\s+FROM|TRUNCATE|DROP\s+TABLE)\s+\w*discovery")
        for name in set(re.findall(r"(?:INTO|FROM)\s+(discovery_\w+)", ROWS)):
            self.assertIn(name, (*TABLES, "discovery_item_settings"))   # migration 033: an upsert, the one table updated in place
        for column in ("run_id", "listing_complete", "gap_reasons", "confidence", "missing_count", "returned_count"):
            self.assertIn(column, SQL)


if __name__ == "__main__":
    unittest.main()
