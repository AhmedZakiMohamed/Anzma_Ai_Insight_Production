"""Create ONE building in Core (a client install has no demo data, so it starts with none).

    python scripts/create_building.py --code SITE-A --name "Head Office"

Idempotent: the same code with the same name again changes nothing (exit 0). The same code with a different name, or a name that already
belongs to another code, is refused (exit 2): this script never renames or re-codes a building. Writes one row to ``buildings`` and nothing else.
Needs the same PG* variables as ``ingestion_admin.py``. Next step: ``provision_runtime_source.py --building-code <code>``.
Exit codes: 0 created or already present, 2 refused / invalid input, 1 database error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import ingestion_admin as admin  # noqa: E402  (one connection rule: PG* variables, fail-closed password)

CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")    # 1-64 characters: the bound the API models give building_code
MAX_NAME = 200


class BuildingError(ValueError):
    """Refused because of a bad input or a conflict. The message is safe to show."""


def create_building(cur, *, code: str, name: str) -> bool:
    """True when the building was inserted, False when it already existed unchanged. The caller owns the transaction."""
    name = (name or "").strip()
    if not CODE.fullmatch(code or ""):
        raise BuildingError("--code must be 1-64 characters: letters, digits, '_', '.', '-', starting with a letter or digit")
    if not name or len(name) > MAX_NAME:
        raise BuildingError(f"--name must be 1-{MAX_NAME} characters")
    cur.execute("SELECT name FROM buildings WHERE building_code = %s", (code,))
    found = cur.fetchone()
    if found is not None:
        if found["name"] == name:
            return False
        raise BuildingError(f"building code {code} already exists with a different name; nothing changed")
    cur.execute("SELECT building_code FROM buildings WHERE name = %s", (name,))
    if cur.fetchone() is not None:
        raise BuildingError("a building with that name already exists under another code; nothing changed")
    cur.execute("INSERT INTO buildings (name, building_code) VALUES (%s, %s)", (name, code))
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--code", required=True, help="stable building code, e.g. SITE-A (never changes afterwards)")
    parser.add_argument("--name", required=True, help="display name, unique")
    args = parser.parse_args(argv)
    conn = None
    try:
        conn = admin.connect()
        with conn.cursor() as cur:
            created = create_building(cur, code=args.code, name=args.name)
        conn.commit()
    except BuildingError as exc:
        if conn is not None:
            conn.rollback()
        print(f"building not created: {exc}", file=sys.stderr)
        return 2
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()
    print(f"Building {args.code}: {'created' if created else 'already exists, unchanged'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
