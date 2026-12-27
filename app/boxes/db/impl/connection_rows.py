"""SQL of the saved BMS connections (migration 032): configuration, encrypted credentials, test history, audit.

Cursor functions: they run on the caller's cursor, never commit and return plain data (the DB box imports no other box). Credentials
are encrypted and decrypted INSIDE PostgreSQL with pgcrypto (``pgp_sym_encrypt`` / ``pgp_sym_decrypt``, AES-256) under a key the
deployment supplies per call; the key is a bound parameter and is never stored. ``connection_columns`` never selects the ciphertext:
only ``connection_secret`` decrypts it, for one connector-runtime test, and its result is never written anywhere.
"""
from __future__ import annotations

from typing import Any, Collection

from app.boxes.db.impl.provider import json_param

_SAFE = """c.connection_id::text AS connection_id, c.name, c.profile_id, c.adapter_id, c.vendor, c.product_model, c.building_id, b.building_code,
           c.settings, (c.secret_ciphertext IS NOT NULL) AS has_secret, c.config_version, c.credentials_version, c.status, c.last_tested_at,
           c.last_success_at, c.last_test_credentials_version, c.created_at, c.updated_at"""
_FROM = "FROM bms_connections c LEFT JOIN buildings b ON b.building_id = c.building_id"
_CIPHER = "'cipher-algo=aes256, compress-algo=0'"
MAX_CONNECTIONS = 200
MAX_TEST_HISTORY = 20


def connections_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.bms_connections') IS NOT NULL AND to_regclass('public.bms_connection_tests') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def list_connection_rows(cur, building_ids: Collection[int] | None) -> list[dict[str, Any]]:
    """Building scope in SQL: None = every connection; a collection = those buildings only (a connection without a building is then hidden)."""
    if building_ids is None:
        cur.execute(f"SELECT {_SAFE} {_FROM} ORDER BY lower(c.name) LIMIT %s", (MAX_CONNECTIONS,))
    else:
        cur.execute(f"SELECT {_SAFE} {_FROM} WHERE c.building_id = ANY(%s) ORDER BY lower(c.name) LIMIT %s", (list(building_ids), MAX_CONNECTIONS))
    return [dict(r) for r in cur.fetchall()]


def get_connection_row(cur, connection_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    cur.execute(f"SELECT {_SAFE} {_FROM} WHERE c.connection_id = %s::uuid" + (" FOR UPDATE OF c" if lock else ""), (connection_id,))
    row = cur.fetchone()
    return dict(row) if row else None


def connection_secret(cur, connection_id: str, key: str) -> str | None:
    """The decrypted credential JSON text, or None when the connection has none. A wrong key raises the driver's DataError."""
    cur.execute("SELECT CASE WHEN secret_ciphertext IS NULL THEN NULL ELSE pgp_sym_decrypt(secret_ciphertext, %s) END AS secret "
                "FROM bms_connections WHERE connection_id = %s::uuid", (key, connection_id))
    row = cur.fetchone()
    return None if row is None else row["secret"]


def name_taken(cur, name: str, except_id: str | None = None) -> bool:
    cur.execute("SELECT 1 FROM bms_connections WHERE name_key = lower(btrim(%s)) AND (%s::uuid IS NULL OR connection_id <> %s::uuid)",
                (name, except_id, except_id))
    return cur.fetchone() is not None


def insert_connection(cur, *, name: str, profile_id: str, adapter_id: str, vendor: str | None, product_model: str | None,
                      building_id: int | None, settings: dict[str, Any], secret_json: str | None, key: str, key_id: str,
                      user_id: int | None) -> str:
    cur.execute(
        f"""INSERT INTO bms_connections (name, profile_id, adapter_id, vendor, product_model, building_id, settings,
                                         secret_ciphertext, secret_key_id, created_by, updated_by)
            VALUES (btrim(%s), %s, %s, %s, %s, %s, %s,
                    CASE WHEN %s::text IS NULL THEN NULL ELSE pgp_sym_encrypt(%s::text, %s, {_CIPHER}) END,
                    CASE WHEN %s::text IS NULL THEN NULL ELSE %s END, %s, %s)
            RETURNING connection_id::text AS connection_id""",
        (name, profile_id, adapter_id, vendor, product_model, building_id, json_param(cur, settings),
         secret_json, secret_json, key, secret_json, key_id, user_id, user_id))
    return cur.fetchone()["connection_id"]


def update_connection(cur, connection_id: str, *, name: str, vendor: str | None, product_model: str | None, building_id: int | None,
                      settings: dict[str, Any], replace_secret_json: str | None, key: str, key_id: str, credentials_changed: bool,
                      user_id: int | None) -> None:
    """Rewrites the configuration. ``replace_secret_json`` None keeps the stored credential. The status returns to 'untested' only when the
    destination settings or the credentials changed (the tested configuration no longer exists); a rename keeps it, so editing a name can
    never clear the lock that follows a failed authentication. The test history is kept."""
    cur.execute(
        f"""UPDATE bms_connections
               SET name = btrim(%s), vendor = %s, product_model = %s, building_id = %s, settings = %s,
                   secret_ciphertext = CASE WHEN %s::text IS NULL THEN secret_ciphertext ELSE pgp_sym_encrypt(%s::text, %s, {_CIPHER}) END,
                   secret_key_id = CASE WHEN %s::text IS NULL THEN secret_key_id ELSE %s END,
                   config_version = config_version + 1,
                   credentials_version = credentials_version + (CASE WHEN %s THEN 1 ELSE 0 END),
                   status = CASE WHEN settings IS DISTINCT FROM %s OR %s THEN 'untested' ELSE status END,
                   updated_by = %s, updated_at = now()
             WHERE connection_id = %s::uuid""",
        (name, vendor, product_model, building_id, json_param(cur, settings), replace_secret_json, replace_secret_json, key,
         replace_secret_json, key_id, credentials_changed, json_param(cur, settings), credentials_changed, user_id, connection_id))


def delete_connection(cur, connection_id: str) -> bool:
    cur.execute("DELETE FROM bms_connections WHERE connection_id = %s::uuid RETURNING 1", (connection_id,))
    return cur.fetchone() is not None


def insert_test_result(cur, connection_id: str, *, status: str, ok: bool, category: str | None, code: str | None, failed_stage: str | None,
                       warnings: list[str], stages: list[dict[str, Any]], duration_ms: int, config_version: int, credentials_version: int,
                       user_id: int | None) -> int:
    cur.execute(
        """INSERT INTO bms_connection_tests (connection_id, duration_ms, status, ok, category, code, failed_stage, warnings, stages,
                                             config_version, credentials_version, requested_by)
           VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING test_id""",
        (connection_id, duration_ms, status, ok, category, code, failed_stage, warnings, json_param(cur, stages), config_version,
         credentials_version, user_id))
    return cur.fetchone()["test_id"]


def claim_connection_test(cur, connection_id: str) -> None:
    """Stamp the start of a test inside the caller's transaction (row already locked): the next request sees the cooldown."""
    cur.execute("UPDATE bms_connections SET last_tested_at = now() WHERE connection_id = %s::uuid", (connection_id,))


def record_connection_status(cur, connection_id: str, *, status: str, credentials_version: int) -> None:
    """The overall state after a test. ``last_success_at`` moves only for a passing test."""
    cur.execute(
        """UPDATE bms_connections
              SET status = %s, last_tested_at = now(), last_test_credentials_version = %s,
                  last_success_at = CASE WHEN %s IN ('connected','connected_with_warnings') THEN now() ELSE last_success_at END
            WHERE connection_id = %s::uuid""",
        (status, credentials_version, status, connection_id))


def recent_test_rows(cur, connection_id: str, limit: int = MAX_TEST_HISTORY) -> list[dict[str, Any]]:
    cur.execute("""SELECT test_id, tested_at, duration_ms, status, ok, category, code, failed_stage, warnings, stages,
                          config_version, credentials_version
                     FROM bms_connection_tests WHERE connection_id = %s::uuid ORDER BY tested_at DESC, test_id DESC LIMIT %s""",
                (connection_id, min(limit, MAX_TEST_HISTORY)))
    return [dict(r) for r in cur.fetchall()]


def last_test_row(cur, connection_id: str) -> dict[str, Any] | None:
    rows = recent_test_rows(cur, connection_id, 1)
    return rows[0] if rows else None


def insert_connection_audit(cur, *, actor_user_id: int | None, actor_email: str | None, action: str, connection_id: str,
                            detail: dict[str, Any], source_ip: str | None = None) -> None:
    cur.execute("""INSERT INTO audit_log (actor_user_id, actor_email, action, target_type, target_id, detail, source_ip)
                   VALUES (%s, %s, %s, 'bms_connection', %s, %s, %s)""",
                (actor_user_id, actor_email, action, connection_id, json_param(cur, detail), source_ip))
