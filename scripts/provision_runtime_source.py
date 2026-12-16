"""Provision one Core ingestion source for the connector runtime and hand its key over as a secret FILE.

What it does (idempotent; safe to run again):
  1. creates the source ``--source-code`` in building ``--building-code`` if it does not exist (as ``ingestion_admin.py create-source``);
  2. writes the source's one-time API key to ``<--secrets-dir>/<--key-ref>`` (mode 0400, atomic, never overwritten);
  3. maps every ``--map EXTERNAL_ID=ASSET_CODE`` (as ``ingestion_admin.py map-asset``; an existing mapping is left alone).
The key is NEVER printed, logged or placed in an environment variable. Core stores only its SHA-256 hash, so a key cannot be recovered:
if the source exists and its key file is missing, the script stops and tells you to use ``--rotate`` (which issues a NEW key and leaves the old
one active until you revoke it with ``ingestion_admin.py revoke-key``).

The runtime instance file then names the key: ``"core_key_ref": "<--key-ref>"`` (see docs/RUNTIME_DEPLOYMENT.md).
Needs the same PG* variables as ``ingestion_admin.py``.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import ingestion_admin as admin  # noqa: E402
from app.boxes.ingestion.api import asset_identity  # noqa: E402

SAFE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")     # the runtime's file secret store accepts exactly this


class ProvisionError(RuntimeError):
    pass


def write_secret_file(directory: str, reference: str, value: str, *, uid: int | None = None, gid: int | None = None) -> Path:
    """Create ``directory/reference`` with mode 0400. Refuses to overwrite. The value never appears in an error."""
    if not SAFE_REFERENCE.fullmatch(reference) or ".." in reference:
        raise ProvisionError("--key-ref must be a plain file name: letters, digits, '_', '.', '-'")
    target_dir = Path(directory)
    if not target_dir.is_dir():
        raise ProvisionError("--secrets-dir does not exist or is not a directory")
    target = target_dir / reference
    if target.exists() or target.is_symlink():
        raise ProvisionError("the key file already exists; it is never overwritten")
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(value + "\n")
        os.chmod(tmp, 0o400)
        if uid is not None or gid is not None:
            os.chown(tmp, -1 if uid is None else uid, -1 if gid is None else gid)
        os.link(tmp, target)             # atomic and fails (rather than replaces) if the name appeared meanwhile
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return target


def provision(cur, *, source_code: str, building_code: str, connector_name: str, connector_version: str, secrets_dir: str,
              key_ref: str, mappings: list[tuple[str, str]], rotate: bool = False, uid: int | None = None,
              gid: int | None = None) -> dict:
    """Returns a summary with no secret in it: ``{"source", "created", "key_file", "key_prefix", "mapped", "already_mapped"}``."""
    if not SAFE_REFERENCE.fullmatch(key_ref) or ".." in key_ref:
        raise ProvisionError("--key-ref must be a plain file name: letters, digits, '_', '.', '-'")
    key_path = Path(secrets_dir) / key_ref
    cur.execute("SELECT source_id, building_id FROM data_sources WHERE source_code=%s", (source_code,))
    source = cur.fetchone()
    cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
    building = cur.fetchone()
    if not building:
        raise ProvisionError("unknown building: --building-code must match an existing building")
    created = False
    key = prefix = credential_id = None
    if source is None:
        if key_path.exists():
            raise ProvisionError("a key file with that name exists but the source does not; refusing to continue")
        cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                       VALUES (%s,%s,%s,%s) RETURNING source_id""",
                    (source_code, building["building_id"], connector_name, connector_version))
        source_id, created = cur.fetchone()["source_id"], True
        key, prefix, credential_id = admin.issue_key(cur, source_id)
    else:
        if source["building_id"] != building["building_id"]:
            raise ProvisionError("the source exists in a different building; refusing to continue")
        source_id = source["source_id"]
        if rotate:
            key, prefix, credential_id = admin.issue_key(cur, source_id)
        elif not key_path.exists():
            raise ProvisionError("the source exists but its key file does not (a key cannot be recovered): rerun with --rotate to issue a new key")
    mapped = already = 0
    identity = asset_identity(cur)
    for external_id, asset_code in mappings:
        result = identity.map_asset(source_code=source_code, external_id=external_id, asset_code=asset_code)
        mapped, already = mapped + bool(result.created), already + (not result.created)
    return {"source": source_code, "created": created, "key": key, "key_prefix": prefix, "key_file": str(key_path),
            "mapped": mapped, "already_mapped": already, "credential_id": credential_id}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source-code", required=True)
    parser.add_argument("--building-code", required=True)
    parser.add_argument("--connector-name", required=True)
    parser.add_argument("--connector-version", required=True)
    parser.add_argument("--secrets-dir", required=True, help="the runtime's secrets directory (ANZMA_SECRETS_DIR)")
    parser.add_argument("--key-ref", help="secret reference = key file name (default: <source-code>-core-key)")
    parser.add_argument("--map", action="append", default=[], metavar="EXTERNAL_ID=ASSET_CODE")
    parser.add_argument("--rotate", action="store_true", help="issue a NEW key for an existing source and write it to a new key file name")
    parser.add_argument("--owner-uid", type=int, help="chown the key file to this uid (the runtime image runs as 10001)")
    parser.add_argument("--owner-gid", type=int)
    args = parser.parse_args(argv)
    key_ref = args.key_ref or f"{args.source_code.lower()}-core-key"
    mappings = []
    for item in args.map:
        external_id, sep, asset_code = item.partition("=")
        if not sep or not external_id or not asset_code:
            parser.error(f"--map {item!r}: expected EXTERNAL_ID=ASSET_CODE")
        mappings.append((external_id, asset_code))
    conn = None
    try:
        conn = admin.connect()
        with conn.cursor() as cur:
            summary = provision(cur, source_code=args.source_code, building_code=args.building_code,
                                connector_name=args.connector_name, connector_version=args.connector_version,
                                secrets_dir=args.secrets_dir, key_ref=key_ref, mappings=mappings, rotate=args.rotate,
                                uid=args.owner_uid, gid=args.owner_gid)
            if summary["key"]:
                # Commit the credential only after the file is safely written: a failed write rolls the key back (nothing is lost).
                write_secret_file(args.secrets_dir, key_ref, summary["key"], uid=args.owner_uid, gid=args.owner_gid)
        conn.commit()
        if summary["key"]:
            admin.audit_event("KEY_CREATED" if summary["created"] else "KEY_ROTATED", args.source_code, summary["key_prefix"],
                              summary["credential_id"], "SUCCESS")
    except ProvisionError as exc:
        if conn is not None:
            conn.rollback()
        print(f"provisioning stopped: {exc}", file=sys.stderr)
        return 2
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()
    state = "created" if summary["created"] else "already existed"
    print(f"Source {summary['source']}: {state}.")
    print(f"Key file: {summary['key_file']} ({'written now' if summary['key'] else 'already present, unchanged'}; prefix {summary['key_prefix'] or 'unchanged'}).")
    print(f"Asset mappings: {summary['mapped']} added, {summary['already_mapped']} already present.")
    print(f'Add to the instance file:  "core_key_ref": "{key_ref}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
