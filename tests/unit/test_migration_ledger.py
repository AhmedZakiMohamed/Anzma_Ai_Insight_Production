"""scripts/apply_migrations.py does not record what it applied: every migration from 006 on must do it itself."""
from pathlib import Path


def test_every_migration_records_itself():
    folder = Path(__file__).resolve().parents[2] / "db" / "migrations"
    missing = [f.name for f in sorted(folder.glob("*.sql")) if f.name >= "006"
               and not ("INSERT INTO schema_migrations" in (sql := f.read_text(encoding="utf-8")) and f"'{f.stem}'" in sql)]
    assert missing == []
