"""Create the Anzma support accounts of an install (Administrator role, users.is_vendor; migration 040).

Run at install, on the server that hosts the database, one --account per engineer:
    python scripts/create_anzma_accounts.py --account a@anzma.example "Engineer A" --account b@anzma.example "Engineer B"

Passwords are never command-line arguments: each is prompted for twice. For a single account the environment variable
ANZMA_VENDOR_PASSWORD is used instead when set. Nothing here prints a password or its hash.
Safe to rerun: an existing Anzma account is left unchanged (its password too); an email that belongs to any other account
refuses the whole run. All accounts and their audit_log rows are created in ONE transaction.
Exit codes: 0 done (or dry-run ok), 2 refused / invalid input, 1 database error.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.create_first_admin import LOCK_SQL, FirstAdminError, connect, normalize_email  # noqa: E402

from app.boxes.identity.api import PasswordPolicyError, hash_password, validate_password


def create_vendor_account(cur, *, email: str, display_name: str, password_hash: str, actor: str) -> int | None:
    """The new user id, or None when this Anzma account already exists. The caller owns the transaction."""
    cur.execute("SELECT role_id FROM roles WHERE is_system AND name = 'Administrator'")
    role = cur.fetchone()
    if role is None:
        raise FirstAdminError("The Administrator role does not exist. Apply migration 017_users_roles_rbac first.")

    cur.execute(LOCK_SQL)
    cur.execute("SELECT is_vendor FROM users WHERE email = %s", (email,))
    existing = cur.fetchone()
    if existing is not None:
        if existing["is_vendor"]:
            return None
        raise FirstAdminError(f"{email} already belongs to an account that is not an Anzma account.")

    cur.execute("""INSERT INTO users (email, display_name, password_hash, auth_provider, status, is_vendor)
                   VALUES (%s, %s, %s, 'local', 'active', true) RETURNING user_id""",
                (email, display_name, password_hash))
    user_id = cur.fetchone()["user_id"]
    cur.execute("INSERT INTO user_roles (user_id, role_id, assigned_by) VALUES (%s, %s, NULL)",
                (user_id, role["role_id"]))
    cur.execute("""INSERT INTO audit_log (actor_user_id, actor_email, action, target_type, target_id, detail)
                   VALUES (NULL, %s, 'user.vendor_account_created', 'user', %s, %s::jsonb)""",
                (actor, str(user_id), json.dumps({"email": email, "role": "Administrator",
                                                  "via": "scripts/create_anzma_accounts.py",
                                                  "host": socket.gethostname()})))
    return user_id


def _read_password(email: str, *, use_env: bool) -> str:
    password = os.getenv("ANZMA_VENDOR_PASSWORD") if use_env else None
    if not password:
        if not sys.stdin.isatty():
            raise FirstAdminError("No terminal to prompt on. Run from a terminal, or create one account at a time "
                                  "with ANZMA_VENDOR_PASSWORD set.")
        password = getpass.getpass(f"Password for {email}: ")
        if password != getpass.getpass("Repeat password: "):
            raise FirstAdminError("The two passwords do not match.")
    try:
        validate_password(password, email=email)
    except PasswordPolicyError as exc:
        raise FirstAdminError(str(exc)) from exc
    return password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account", nargs=2, action="append", required=True, metavar=("EMAIL", "DISPLAY_NAME"))
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--dry-run", action="store_true", help="run every check, then roll back (creates nothing)")
    args = parser.parse_args()

    try:
        accounts = [(normalize_email(email), name.strip()) for email, name in args.account]
        if not all(name for _, name in accounts):
            raise FirstAdminError("The display name must not be empty.")
        print(f"Target: host={os.getenv('PGHOST', 'localhost')} port={os.getenv('PGPORT', '5432')} "
              f"database={os.getenv('PGDATABASE', 'anzma')}")
        if not (args.yes or args.dry_run):
            emails = ", ".join(email for email, _ in accounts)
            if not sys.stdin.isatty() or input(f"Create Anzma accounts {emails}? [y/N] ").strip().lower() != "y":
                raise FirstAdminError("Cancelled. Re-run with --yes to skip the confirmation.")
        hashes = [hash_password(_read_password(email, use_env=len(accounts) == 1)) for email, _ in accounts]
    except FirstAdminError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    conn = None
    try:
        conn = connect()
        actor = f"cli:{getpass.getuser()}@{socket.gethostname()}"
        results = []
        with conn.cursor() as cur:
            for (email, name), password_hash in zip(accounts, hashes):
                user_id = create_vendor_account(cur, email=email, display_name=name, password_hash=password_hash,
                                                actor=actor)
                results.append(f"{email}: already exists, unchanged" if user_id is None
                               else f"{email}: created (user_id={user_id})")
        if args.dry_run:
            conn.rollback()
            print("DRY RUN ok. Nothing was written.")
        else:
            conn.commit()
            print("\n".join(results))
        return 0
    except FirstAdminError as exc:
        if conn is not None:
            conn.rollback()
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # database unreachable, constraint violation, ...
        if conn is not None:
            conn.rollback()
        print(f"ERROR: {type(exc).__name__}: {str(exc).strip()[:300]}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
