"""Migration 029 (Discovery classification): file-convention checks, no database needed. The SQL is not executed here. The tables are
kept and no longer written (connector-labels stage 6)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "029_discovery_classification.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))
TABLES = ("discovery_class_runs", "discovery_proposals")


class Migration029(unittest.TestCase):
    def test_numbering_is_unique_and_029_follows_028(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("029"), 1)
        self.assertIn("028", numbers)

    def test_apply_and_reapply_are_safe(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        for table in TABLES:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", SQL)
        self.assertEqual(len(re.findall(r"CREATE INDEX", SQL)), len(re.findall(r"CREATE INDEX IF NOT EXISTS", SQL)))
        self.assertIn(f"INSERT INTO schema_migrations(version) VALUES ('{FILE.stem}')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)

    def test_it_is_additive(self):
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP|DELETE FROM|UPDATE|ALTER TABLE)\b")
        self.assertNotRegex(SQL, r"(?i)REFERENCES\s+(assets|users|asset_external_ids)\b")   # no link into Core rows or identity

    def test_the_new_tables_are_in_the_schema_verifier(self):
        verifier = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for table in TABLES:
            self.assertIn(f"('{table}')", verifier)

    def test_the_two_safety_nets_stay_in_the_table(self):
        self.assertRegex(SQL, r"CHECK \(\(state IN \('approved','rejected'\)\) = \(decided_by IS NOT NULL AND decided_at IS NOT NULL\)\)")
        self.assertRegex(SQL, r"CHECK \(NOT safety OR state <> 'auto_approved'\)")



if __name__ == "__main__":
    unittest.main()
