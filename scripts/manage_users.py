"""Emergency local-user administration CLI (migration 017 + 018 required).

Examples:
    python scripts/manage_users.py reset-password --email admin@example.com
    python scripts/manage_users.py disable-user --email operator@example.com
    python scripts/manage_users.py enable-user --email operator@example.com

Passwords are prompted for twice and are never accepted as command-line arguments.
Each successful operation and audit record commits in the same transaction.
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
from scripts._pg import pg_password  # noqa: E402

from app.boxes.identity.api import PasswordPolicyError, hash_password, revoke_user_sessions, validate_password

LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'))"


class UserAdminError(Exception):
    """A safe, actionable refusal suitable for CLI output."""


class LastAdministratorError(UserAdminError):
    pass


def _actor() -> str:
    return f"cli:{getpass.getuser()}@{socket.gethostname()}"


def _audit(cur, *, actor: str, action: str, user_id: int, email: str, detail: dict) -> None:
    cur.execute("""INSERT INTO audit_log(actor_user_id,actor_email,action,target_type,target_id,detail)
                   VALUES (NULL,%s,%s,'user',%s,%s::jsonb)""",
                (actor, action, str(user_id), json.dumps({"email": email, "via": "scripts/manage_users.py", **detail})))


def _select_user(cur, email: str):
    cur.execute("""SELECT u.user_id,u.email,u.display_name,u.status,u.is_vendor,
                          EXISTS (SELECT 1 FROM user_roles ur JOIN roles r USING(role_id)
                                   WHERE ur.user_id=u.user_id AND r.is_system AND r.name='Administrator') AS is_admin
                     FROM users u WHERE u.email=%s FOR UPDATE""", (email.strip().lower(),))
    row = cur.fetchone()
    if row is None:
        raise UserAdminError(f"No user found for {email.strip().lower()}.")
    if row.get("is_vendor"):
        raise UserAdminError("This is an Anzma support account; only an Anzma account can change it.")
    return row


def reset_password(cur, *, email: str, password_hash: str, actor: str) -> int:
    cur.execute(LOCK_SQL)
    user = _select_user(cur, email)
    cur.execute("UPDATE users SET password_hash=%s,failed_login_count=0,locked_until=NULL WHERE user_id=%s",
                (password_hash, user["user_id"]))
    revoked = revoke_user_sessions(cur, user["user_id"])
    _audit(cur, actor=actor, action="user.password_reset", user_id=user["user_id"], email=user["email"],
           detail={"sessions_revoked": revoked})
    return user["user_id"]


def disable_user(cur, *, email: str, actor: str) -> tuple[int, int]:
    cur.execute(LOCK_SQL)
    user = _select_user(cur, email)
    if user["status"] == "active" and user["is_admin"]:
        cur.execute("""SELECT count(*) AS n FROM users u JOIN user_roles ur USING(user_id)
                         JOIN roles r USING(role_id)
                        WHERE r.is_system AND r.name='Administrator' AND u.status='active' AND NOT u.is_vendor""")
        if cur.fetchone()["n"] <= 1:
            raise LastAdministratorError(
                "Cannot disable the last active Administrator. Activate another Administrator first."
            )
    cur.execute("UPDATE users SET status='disabled' WHERE user_id=%s AND status<>'disabled'",
                (user["user_id"],))
    revoked = revoke_user_sessions(cur, user["user_id"])
    _audit(cur, actor=actor, action="user.disabled", user_id=user["user_id"], email=user["email"],
           detail={"sessions_revoked": revoked, "was_admin": bool(user["is_admin"])})
    return user["user_id"], revoked


def enable_user(cur, *, email: str, actor: str) -> int:
    cur.execute(LOCK_SQL)
    user = _select_user(cur, email)
    cur.execute("UPDATE users SET status='active' WHERE user_id=%s AND status<>'active'",
                (user["user_id"],))
    revoked = revoke_user_sessions(cur, user["user_id"]) if user["status"] != "active" else 0
    _audit(cur, actor=actor, action="user.enabled", user_id=user["user_id"], email=user["email"],
           detail={"previous_status": user["status"], "sessions_revoked": revoked})
    return user["user_id"]


def connect():
    from app.boxes.db import api as da
    return da.connect(host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
                      dbname=os.getenv("PGDATABASE", "anzma"), user=os.getenv("PGUSER", "postgres"),
                      password=pg_password())


def _password_hash(email: str) -> str:
    first = getpass.getpass("New password: ")
    second = getpass.getpass("Repeat new password: ")
    if first != second:
        raise UserAdminError("The two passwords do not match.")
    try:
        validate_password(first, email=email)
    except PasswordPolicyError as exc:
        raise UserAdminError(str(exc)) from exc
    return hash_password(first)


def _confirm(args, prompt: str) -> None:
    if args.yes:
        return
    if not sys.stdin.isatty() or input(f"{prompt} [y/N] ").strip().lower() != "y":
        raise UserAdminError("Cancelled. Re-run with --yes to skip the confirmation.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("reset-password", "disable-user", "enable-user"):
        action = sub.add_parser(command)
        action.add_argument("--email", required=True)
        action.add_argument("--yes", action="store_true", help="skip the interactive action confirmation")
    args = parser.parse_args(argv)
    email = args.email.strip().lower()
    if not email or "@" not in email:
        print("REFUSED: provide a valid --email.", file=sys.stderr)
        return 2
    try:
        if args.command == "reset-password":
            _confirm(args, f"Reset password and revoke all sessions for {email}?")
            password_hash = _password_hash(email)
        else:
            _confirm(args, f"{args.command.replace('-', ' ').capitalize()} {email}?")
            password_hash = None
        print(f"Target: host={os.getenv('PGHOST', 'localhost')} port={os.getenv('PGPORT', '5432')} "
              f"database={os.getenv('PGDATABASE', 'anzma')}")
    except UserAdminError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            if args.command == "reset-password":
                user_id = reset_password(cur, email=email, password_hash=password_hash, actor=_actor())
                message = f"Password reset for {email}; all existing sessions were revoked."
            elif args.command == "disable-user":
                user_id, revoked = disable_user(cur, email=email, actor=_actor())
                message = f"Disabled {email}; revoked {revoked} session(s)."
            else:
                user_id = enable_user(cur, email=email, actor=_actor())
                message = f"Enabled {email}."
        conn.commit()
        print(f"SUCCESS: {message} (user_id={user_id}).")
        return 0
    except LastAdministratorError as exc:
        if conn is not None:
            conn.rollback()
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except UserAdminError as exc:
        if conn is not None:
            conn.rollback()
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        # PostgreSQL trigger is the final race-safe guard; translate its exact refusal to useful CLI text.
        primary = getattr(getattr(exc, "diag", None), "message_primary", "") or str(exc)
        state = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
        if state == "23000" and "last active administrator" in primary.lower():
            print("REFUSED: Cannot disable the last active Administrator. Activate another Administrator first.",
                  file=sys.stderr)
            return 2
        print(f"ERROR: {type(exc).__name__}: {primary.strip()[:300]}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
