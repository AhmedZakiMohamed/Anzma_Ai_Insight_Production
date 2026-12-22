"""Migration 030 (a safety proposal may be auto_approved): file-convention checks, no database. The SQL is not executed here; the
integration test tests/integration/test_discovery_classification_store.py stores such a row."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
FILE = MIGRATIONS / "030_discovery_safety_auto_approved.sql"


def sql() -> str:
    return "\n".join(line for line in FILE.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


class Migration030(unittest.TestCase):
    def test_numbering_is_unique_and_030_follows_029(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("030"), 1)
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


if __name__ == "__main__":
    unittest.main()
