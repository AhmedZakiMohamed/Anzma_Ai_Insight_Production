"""Migration 031 (inventory/1.3 labels): file-convention checks, no database."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL = "\n".join(line for line in (ROOT / "db" / "migrations" / "031_inventory_v13_labels.sql").read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("--")) if (ROOT / "db" / "migrations" / "031_inventory_v13_labels.sql").exists() else ""
COLUMNS = ("role", "system", "category", "safety", "number", "vendor")


def test_it_is_one_additive_rerunnable_transaction():
    assert SQL.lstrip().startswith("BEGIN;") and SQL.rstrip().endswith("COMMIT;")
    assert all(f"ADD COLUMN IF NOT EXISTS {c} " in SQL for c in COLUMNS)
    assert "contract_version IN ('inventory/1.1','inventory/1.2','inventory/1.3')" in SQL
    assert "VALUES ('031_inventory_v13_labels')" in SQL and "ON CONFLICT (version) DO NOTHING" in SQL
    for word in ("TRUNCATE", "DELETE FROM", "UPDATE ", "DROP TABLE", "DROP COLUMN"):
        assert word not in SQL.upper()


def test_the_db_box_writes_the_columns_and_the_verifier_knows_them():
    rows = (ROOT / "app" / "boxes" / "db" / "impl" / "inventory_rows.py").read_text(encoding="utf-8")
    verify = (ROOT / "scripts" / "verify_schema.sql").read_text(encoding="utf-8")
    for c in COLUMNS:
        assert f'a.get("{c}")' in rows
        assert f"('inventory_snapshot_assets','{c}')" in verify
