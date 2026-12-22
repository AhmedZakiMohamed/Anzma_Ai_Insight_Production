"""Migration 033 (Discovery labels and item settings): file-convention checks, no database."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "db" / "migrations" / "033_discovery_labels.sql"
SQL = "\n".join(line for line in PATH.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")) if PATH.exists() else ""


def test_it_is_one_additive_rerunnable_transaction():
    assert SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;")
    for table in ("discovery_raw_nodes", "discovery_tree_nodes"):
        assert f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS labels " in SQL
    assert "CREATE TABLE IF NOT EXISTS discovery_item_settings" in SQL and "PRIMARY KEY (source_id, test_data, external_id)" in SQL
    assert "VALUES ('033_discovery_labels')" in SQL and "ON CONFLICT (version) DO NOTHING" in SQL
    for word in ("TRUNCATE", "DELETE FROM", "UPDATE ", "DROP TABLE", "DROP COLUMN"):
        assert word not in SQL.upper()


def test_the_verifier_knows_the_new_table_and_columns():
    verify = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
    for wanted in ("('discovery_item_settings')", "('discovery_raw_nodes','labels')", "('discovery_tree_nodes','labels')"):
        assert wanted in verify
