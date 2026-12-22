"""Migration 029 (Discovery classification): file-convention checks, no database needed. The SQL has NOT been executed by any test;
the DB box's classification SQL is only checked statically here."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from app.boxes.discovery.types import KINDS, PROPOSAL_STATES

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
FILE = MIGRATIONS / "029_discovery_classification.sql"
TEXT = FILE.read_text(encoding="utf-8")
SQL = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("--"))
TABLES = ("discovery_class_runs", "discovery_proposals")
ROWS = (ROOT / "app" / "boxes" / "db" / "impl" / "discovery_class_rows.py").read_text(encoding="utf-8")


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

    def test_kinds_and_states_match_the_code(self):
        self.assertEqual(tuple(re.findall(r"'([a-z_]+)'", re.search(r"kind IN \(([^)]*)\)", SQL).group(1))), KINDS)
        self.assertEqual(tuple(re.findall(r"'([a-z_]+)'", re.search(r"state IN \(([^)]*)\)\)\s*,\s*safety", SQL).group(1))), PROPOSAL_STATES)

    def test_the_new_tables_are_in_the_schema_verifier(self):
        verifier = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
        for table in TABLES:
            self.assertIn(f"('{table}')", verifier)

    def test_the_db_box_never_writes_core_and_only_deletes_old_classification(self):
        self.assertNotRegex(ROWS, r"(?i)\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(assets|buildings|asset_external_ids|data_sources|locations)\b")
        self.assertNotRegex(ROWS, r"(?i)\b(INSERT\s+INTO|DELETE\s+FROM|UPDATE|TRUNCATE|DROP\s+TABLE)\s+discovery_(runs|raw_nodes|tree_nodes|audit)\b")
        self.assertEqual(sorted(re.findall(r"DELETE FROM (\w+)", ROWS)), ["discovery_class_runs", "discovery_proposals"])
        for name in set(re.findall(r"(?:INTO|FROM|UPDATE)\s+(discovery_\w+)", ROWS)):
            if name != "discovery_runs":   # read only, to tell test data from live; writes are refused above
                self.assertIn(name, TABLES)
        for column in ("class_run_id", "multi_building", "asset_candidates", "metric_suggestions", "decided_by", "decided_at", "safety"):
            self.assertIn(column, SQL)

    def test_the_two_safety_nets_stay_in_the_table(self):
        self.assertRegex(SQL, r"CHECK \(\(state IN \('approved','rejected'\)\) = \(decided_by IS NOT NULL AND decided_at IS NOT NULL\)\)")
        self.assertRegex(SQL, r"CHECK \(NOT safety OR state <> 'auto_approved'\)")

    def test_a_decision_only_updates_a_proposal_that_still_needs_review(self):
        update = re.search(r"UPDATE discovery_proposals SET.*?RETURNING", ROWS, re.S).group(0)
        self.assertIn("state = 'needs_review'", update)


if __name__ == "__main__":
    unittest.main()
