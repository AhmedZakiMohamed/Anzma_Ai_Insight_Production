"""Migration 023 (R3-3, step 12) drops the five 016 app_* identity tables. Text/ordering checks, no database needed.

The real proof (empty database, every migration in order) is the isolated runner, scripts/test/run_integration.sh."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
F016 = (MIGRATIONS / "016_managed_identity_rbac.sql").read_text(encoding="utf-8")
F022 = (MIGRATIONS / "022_connector_management.sql").read_text(encoding="utf-8")
F023 = (MIGRATIONS / "023_drop_managed_identity_rbac.sql").read_text(encoding="utf-8")
SQL023 = "\n".join(line for line in F023.splitlines() if not line.lstrip().startswith("--"))
TABLES_016 = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", F016)


class Migration023(unittest.TestCase):
    def test_it_runs_last_and_the_runner_order_is_016_022_023(self):
        names = [p.name for p in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")) if int(p.name[:3]) >= 6]
        # 023 stays right after 022 (later migrations, e.g. 024, may follow it).
        self.assertEqual(names.index("023_drop_managed_identity_rbac.sql"), names.index("022_connector_management.sql") + 1)
        self.assertLess(names.index("016_managed_identity_rbac.sql"), names.index("022_connector_management.sql"))
        self.assertLess(names.index("022_connector_management.sql"), names.index("023_drop_managed_identity_rbac.sql"))
        self.assertEqual([n[:3] for n in names].count("023"), 1)

    def test_it_drops_exactly_the_tables_016_created_children_first(self):
        self.assertEqual(set(TABLES_016), {"app_users", "app_roles", "app_user_role_grants", "app_sessions",
                                           "app_authorization_audit"})
        dropped = re.findall(r"DROP TABLE IF EXISTS (\w+);", SQL023)
        self.assertEqual(set(dropped), set(TABLES_016))
        self.assertEqual(len(dropped), len(TABLES_016))
        self.assertEqual(dropped[-1], "app_users")                                   # referenced by three of the others
        self.assertLess(dropped.index("app_user_role_grants"), dropped.index("app_roles"))

    def test_it_never_cascades_and_touches_no_other_table(self):
        self.assertNotRegex(SQL023, r"(?i)\bCASCADE\b")
        self.assertNotRegex(SQL023, r"(?i)\b(DELETE|TRUNCATE|UPDATE)\b")
        for kept in ("users", "roles", "user_sessions", "account_tokens", "audit_log"):
            self.assertNotRegex(SQL023, rf"(?i)DROP TABLE[^;]*\b{kept}\b")

    def test_every_022_foreign_key_to_app_users_is_dropped_by_name_before_the_tables(self):
        fks = []   # (table, column) of each REFERENCES app_users(...) in 022; PostgreSQL names such a constraint <table>_<column>_fkey
        table = None
        for line in F022.splitlines():
            m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", line)
            if m:
                table = m.group(1)
            m = re.match(r"\s+(\w+)\s+UUID REFERENCES app_users\(user_id\)", line)
            if m:
                fks.append((table, m.group(1)))
        self.assertEqual(len(fks), 3)
        self.assertEqual(F022.count("REFERENCES app_users"), 3)
        first_drop_table = SQL023.index("DROP TABLE")
        for table, column in fks:
            name = f"{table}_{column}_fkey"
            self.assertRegex(SQL023, rf"ALTER TABLE IF EXISTS {table}\s+DROP CONSTRAINT IF EXISTS {name};")
            self.assertLess(SQL023.index(name), first_drop_table)
            self.assertLessEqual(len(name), 63)                                       # else PostgreSQL truncated the name

    def test_no_other_migration_references_the_dropped_tables(self):
        for path in MIGRATIONS.glob("*.sql"):
            if path.name[:3] in {"016", "022", "023"}:
                continue
            text = path.read_text(encoding="utf-8")
            for table in TABLES_016:
                self.assertNotIn(table, text, f"{path.name} mentions {table}")

    def test_it_is_one_transaction_and_records_itself_in_the_ledger(self):
        self.assertTrue(SQL023.strip().startswith("BEGIN;") and SQL023.strip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('023_drop_managed_identity_rbac')", SQL023)

    def test_no_application_or_script_code_uses_the_dropped_tables(self):
        paths = list((ROOT / "app").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py")) + \
            list((ROOT / "scripts").rglob("*.sh"))
        for path in paths:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for table in TABLES_016:
                self.assertNotIn(table, text, f"{path.relative_to(ROOT)} uses {table}")


if __name__ == "__main__":
    unittest.main()
