"""Migration 024 (Administrator all-scope guard): file-convention checks, no database needed.
The behaviour proof is tests/integration/test_admin_scope_guard.py on a disposable PostgreSQL."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
FILE = MIGRATIONS / "024_administrator_all_scope_guard.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))


class Migration024(unittest.TestCase):
    def test_numbering_is_unique_and_024_follows_023(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("024"), 1)
        self.assertIn("023", numbers)
        self.assertGreater(FILE.name, "023_")

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('024_administrator_all_scope_guard')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)

    def test_it_is_idempotent_and_documents_the_rollback(self):
        self.assertRegex(SQL, r"CREATE OR REPLACE FUNCTION guard_administrator_all_scope")
        self.assertRegex(SQL, r"DROP TRIGGER IF EXISTS trg_administrator_all_scope ON role_scopes;")
        self.assertRegex(SQL, r"(?s)INSERT INTO role_scopes.*AND NOT EXISTS")           # no duplicate all-scope row on re-run
        self.assertIn("ROLLBACK NOTE", TEXT)
        self.assertIn("DROP TRIGGER IF EXISTS trg_administrator_all_scope", TEXT)

    def test_the_guard_is_a_deferred_constraint_trigger_not_a_row_trigger(self):
        trigger = re.search(r"CREATE CONSTRAINT TRIGGER trg_administrator_all_scope(.*?);", SQL, re.S).group(1)
        self.assertRegex(trigger, r"AFTER DELETE OR UPDATE ON role_scopes")
        self.assertRegex(trigger, r"DEFERRABLE INITIALLY DEFERRED")
        self.assertRegex(trigger, r"FOR EACH ROW")
        self.assertNotRegex(SQL, r"(?i)BEFORE DELETE")                                      # would block delete-then-reinsert
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP TABLE)\b")

    def test_a_missing_administrator_role_is_not_an_error(self):
        function = re.search(r"CREATE OR REPLACE FUNCTION guard_administrator_all_scope.*?\$\$ LANGUAGE plpgsql;", SQL, re.S).group(0)
        self.assertRegex(function, r"IF v_admin_role IS NULL THEN RETURN NULL;")             # cascade-deleting the role stays legal
        self.assertIn("ERRCODE='23514'", function)


if __name__ == "__main__":
    unittest.main()
