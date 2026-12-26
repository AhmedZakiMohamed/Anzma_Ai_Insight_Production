"""Preview of ANZMA_DISCOVERY_CREATE_ASSETS (docs/plans/specs/charts/design.md): what the newest discovery runs of one building would
create, and why the other devices would not be linked. Read it BEFORE turning the switch on: a created link cannot be removed.

It runs the real creation path on one connection and rolls everything back, so it shows the refusals the real run would give. Nothing
is kept (database id sequences still move on). Run it at a quiet time: while it runs, mapping a device by hand waits and a real
creation is skipped after 5 s; a preview of test data also makes every new discovery run wait.

    docker compose exec api python scripts/preview_assets.py --source <any source_code of the building>

Source text is printed with escapes. Exit 0 = shown; 1 = a source could not be checked; 2 = no preview."""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts._pg import pg_password  # noqa: E402

from app.boxes.config.api import config_box  # noqa: E402
from app.boxes.db import api as db_api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, discovery_box  # noqa: E402
from app.boxes.ingestion.api import asset_sync  # noqa: E402


class _Step:
    """The sync's "connection": a savepoint of the one real transaction. Commit keeps the step for the later ones; close without it undoes it."""

    def __init__(self, conn):
        self.conn, self.done = conn, False
        self._run("SAVEPOINT preview")

    def _run(self, sql):
        with self.conn.cursor() as cur:
            cur.execute(sql)

    def cursor(self):
        return self.conn.cursor()

    def commit(self):
        self._run("RELEASE SAVEPOINT preview")
        self.done = True

    def close(self):
        if not self.done:
            self._run("ROLLBACK TO SAVEPOINT preview")
            self._run("RELEASE SAVEPOINT preview")


class DryRun:
    def __init__(self, conn):
        self.conn = conn

    def connection(self, **_):
        return _Step(self.conn)

    def discard(self):
        try:
            self.conn.rollback()
        finally:
            self.conn.close()


class _Reads:
    def connection(self, **_):
        return db_api.connect()


def preview(source_code: str, *, accept_test_data: bool) -> dict:
    dry = DryRun(db_api.connect())
    try:
        box = discovery_box(_Reads(), accept_test_data=accept_test_data, asset_sync=asset_sync(dry))
        return box.create_assets(source_code)
    finally:
        dry.discard()


def show(report: dict) -> None:
    for s in report["sources"]:
        kind = {True: "TEST data", False: "live data", None: "no run"}[s["test_data"]]
        print(f"source {s['source_code']}: run {s['run_id']} ({kind})" + (f" -- {s['error']}" if s["error"] else ""))
    counts = Counter()
    for d in report["devices"]:
        what = "would be " + d["outcome"] if d["outcome"] in ("created", "updated") else d["outcome"]
        if d["reason"]:
            what += f" ({d['reason']})"
        counts[what] += 1
        line = f"  {d['source_code']} {d['external_id']!r}: {what}"
        if d["outcome"] in ("created", "updated"):
            x = d["device"]
            line += (f" | name {x['name']!r}, {x['category']}, building {x['building']!r}, floor {x['floor']}, room {x['room']!r}")
        print(line)
    print("counts:")
    for what, n in sorted(counts.items()):
        print(f"  {what}: {n}")
    if not counts:
        print("  no devices")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Show what asset creation would do for one building. Writes nothing.")
    parser.add_argument("--source", required=True, help="source_code of any source of the building")
    args = parser.parse_args(argv)
    pg_password()
    try:
        settings = config_box().load_settings().discovery
        report = preview(args.source, accept_test_data=settings.accept_test_data)
    except DiscoveryError as exc:
        print(f"no preview: {exc.code}", file=sys.stderr)
        return 2
    except db_api.DbUnavailable:
        print("no preview: the database is unavailable", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    print(f"switch ANZMA_DISCOVERY_CREATE_ASSETS is {'ON' if settings.create_assets else 'off'}; this preview writes nothing")
    show(report)
    return 1 if any(s["error"] not in (None, "NO_DISCOVERY_RUN") for s in report["sources"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
