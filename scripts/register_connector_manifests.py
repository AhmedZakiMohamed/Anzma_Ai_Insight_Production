"""Register the packaged connector manifests (``connectors/*/manifest.json``) in Core's ``connector_manifests`` table.

Provisioning step, run once per environment (and again after a connector release): this script, outside Core, is the only place
that reads the manifest files. Core itself never reads connector files; it reads the table. Idempotent: an unchanged manifest is
reported ``unchanged``; the same adapter id and version with different content stops the run (raise the manifest version).
All-or-nothing: one invalid manifest means nothing is written. Needs the same PG* variables as ``ingestion_admin.py``.

    python scripts/register_connector_manifests.py [--dir connectors]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.boxes.ingestion.api import IngestionError, register_manifest_on  # noqa: E402
from scripts import ingestion_admin as admin  # noqa: E402


def load_manifests(directory: Path) -> list[tuple[Path, dict]]:
    found = []
    for path in sorted(directory.glob("*/manifest.json")):
        try:
            found.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"{path}: cannot read the manifest ({type(exc).__name__})")
    return found


def register_all(cur, manifests: list[tuple[Path, dict]]) -> list[tuple[str, str, str]]:
    """(id, version, 'registered' | 'unchanged') per manifest on the caller's cursor; the caller commits or rolls back."""
    results = []
    for _path, doc in manifests:
        outcome = register_manifest_on(cur, doc)
        results.append((outcome.manifest["id"], outcome.manifest["version"], "unchanged" if outcome.replay else "registered"))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(ROOT / "connectors"), help="folder holding <connector>/manifest.json (default: connectors)")
    args = parser.parse_args(argv)
    manifests = load_manifests(Path(args.dir))
    if not manifests:
        print("no manifest.json found; nothing to register", file=sys.stderr)
        return 2
    conn = admin.connect()
    try:
        with conn.cursor() as cur:
            results = register_all(cur, manifests)
        conn.commit()
    except IngestionError as exc:
        conn.rollback()
        print(f"registration stopped, nothing written: {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    for adapter_id, version, state in results:
        print(f"{adapter_id} {version}: {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
