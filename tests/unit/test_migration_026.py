"""Migration 026 (connector manifests): file-convention checks, no database needed. The file must record itself (like 024/025);
the behaviour proof is tests/integration/test_connector_manifests_status.py on a disposable PostgreSQL."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "026_connector_manifests.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))


class Migration026(unittest.TestCase):
    def test_numbering_is_unique_and_026_follows_025(self):
        numbers = [p.name[:3] for p in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")]
        self.assertEqual(numbers.count("026"), 1)
        self.assertIn("025", numbers)

    def test_it_is_one_transaction_that_records_itself_idempotently(self):
        self.assertTrue(SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO schema_migrations(version) VALUES ('026_connector_manifests')", SQL)
        self.assertIn("ON CONFLICT (version) DO NOTHING", SQL)
        self.assertLess(SQL.index("INSERT INTO schema_migrations"), SQL.rindex("COMMIT;"))
        self.assertIn(f"VALUES ('{FILE.stem}')", SQL)

    def test_the_schema_effect_is_additive_and_keeps_every_earlier_scope(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS connector_manifests (", SQL)
        self.assertIn("PRIMARY KEY (adapter_id, version)", SQL)
        for scope in ("ingest:telemetry", "ingest:event", "ingest:state", "ingest:inventory", "ingest:manifest"):
            self.assertIn(f"'{scope}'", SQL)
        self.assertNotRegex(SQL, r"(?i)\b(TRUNCATE|DROP TABLE|DELETE FROM)\b")

    def test_the_new_table_is_in_the_schema_verifier(self):
        self.assertIn("('connector_manifests')", (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
