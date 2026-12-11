"""Create the FIRST administrator of an install (users/roles model from migration 017).

Run once, after migration 017, on the server that hosts the database:
    python scripts/create_first_admin.py --email admin@example.com --display-name "Site Admin"

The password is never a command-line argument: it is prompted for twice, or read from the environment variable
ANZMA_ADMIN_PASSWORD for non-interactive use. Nothing here prints the password or its hash.
The script refuses to run if an ACTIVE administrator already exists (use the admin API/UI after that), and it
creates the user, the Administrator role assignment and an audit_log row in ONE transaction.
Exit codes: 0 created (or dry-run ok), 2 refused / invalid input, 1 database error.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.passwords import PasswordPolicyError, hash_password, validate_password

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'))"  # same lock the DB guards take


class FirstAdminError(Exception):
    """The administrator was not created because of a rule or a bad input. The message is safe to show."""


def normalize_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise FirstAdminError(f"Not a valid email address: {raw!r}")
    return email


def create_first_admin(cur, *, email: str, display_name: str, password_hash: str, actor: str) -> int:
    """Insert the user, assign Administrator and write the audit row. The caller owns the transaction."""
    cur.execute("SELECT role_id FROM roles WHERE is_system AND name = 'Administrator'")
    role = cur.fetchone()
    if role is None:
        raise FirstAdminError("The Administrator role does not exist. Apply migration 017_users_roles_rbac first.")
    role_id = role["role_id"]

    cur.execute(LOCK_SQL)  # serialize with other administrator changes and with a second copy of this script
    cur.execute("""SELECT count(*) AS n
                     FROM user_roles ur JOIN users u ON u.user_id = ur.user_id
                    WHERE ur.role_id = %s AND u.status = 'active'""", (role_id,))
    if cur.fetchone()["n"] > 0:
        raise FirstAdminError("An active administrator already exists. Create further users through the admin API/UI.")
    cur.execute("SELECT 1 AS x FROM users WHERE email = %s", (email,))
    if cur.fetchone() is not None:
        raise FirstAdminError(f"A user with email {email} already exists.")

    cur.execute("""INSERT INTO users (email, display_name, password_hash, auth_provider, status)
                   VALUES (%s, %s, %s, 'local', 'active') RETURNING user_id""",
                (email, display_name, password_hash))
    user_id = cur.fetchone()["user_id"]
    cur.execute("INSERT INTO user_roles (user_id, role_id, assigned_by) VALUES (%s, %s, NULL)", (user_id, role_id))
    cur.execute("""INSERT INTO audit_log (actor_user_id, actor_email, action, target_type, target_id, detail)
                   VALUES (NULL, %s, 'user.first_admin_created', 'user', %s, %s::jsonb)""",
                (actor, str(user_id), json.dumps({"email": email, "role": "Administrator",
                                                  "via": "scripts/create_first_admin.py",
                                                  "host": socket.gethostname()})))
    return user_id


def connect():
    from app.adapters.database import db_adapter as da  # imported here so the pure functions work without a driver
    return da.connect(
        host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE", "anzma"), user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD") or ("" if os.getenv("ANZMA_ENVIRONMENT") == "local" else sys.exit("PGPASSWORD is not set; required unless ANZMA_ENVIRONMENT=local")),
    )


def _read_password(email: str) -> str:
    env_value = os.getenv("ANZMA_ADMIN_PASSWORD")
    if env_value:
        password = env_value
    else:
        if not sys.stdin.isatty():
            raise FirstAdminError("No terminal to prompt on. Set ANZMA_ADMIN_PASSWORD or run from a terminal.")
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            raise FirstAdminError("The two passwords do not match.")
    try:
        validate_password(password, email=email)
    except PasswordPolicyError as exc:
        raise FirstAdminError(str(exc)) from exc
    return password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--dry-run", action="store_true", help="run every check, then roll back (creates nothing)")
    args = parser.parse_args()

    try:
        email = normalize_email(args.email)
        display_name = args.display_name.strip()
        if not display_name:
            raise FirstAdminError("--display-name must not be empty.")
        password = _read_password(email)
        target = (f"host={os.getenv('PGHOST', 'localhost')} port={os.getenv('PGPORT', '5432')} "
                  f"database={os.getenv('PGDATABASE', 'anzma')}")
        print(f"Target: {target}")
        if not (args.yes or args.dry_run):
            if not sys.stdin.isatty() or input(f"Create administrator {email} on this database? [y/N] ").strip().lower() != "y":
                raise FirstAdminError("Cancelled. Re-run with --yes to skip the confirmation.")
        password_hash = hash_password(password)
    except FirstAdminError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            user_id = create_first_admin(cur, email=email, display_name=display_name, password_hash=password_hash,
                                         actor=f"cli:{getpass.getuser()}@{socket.gethostname()}")
        if args.dry_run:
            conn.rollback()
            print(f"DRY RUN ok: would create administrator {email}. Nothing was written.")
        else:
            conn.commit()
            print(f"CREATED administrator {email} (user_id={user_id}).")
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
