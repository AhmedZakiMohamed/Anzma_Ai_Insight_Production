"""Migration 032 and app/boxes/db/impl/connection_rows.py against a REAL PostgreSQL (disposable database only).

Proves what the in-memory unit tests cannot: the DDL and its constraints, pgcrypto encryption (the credential is not stored in clear, a wrong
key cannot read it, the safe column list never returns the ciphertext), the update semantics behind the retry guard, history cascade, and audit.
It contacts no building system. Same harness as test_metric_catalogue_migration.py (base seed + 003-012, then the real runner applies 013-032).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import errors
from psycopg.rows import dict_row

from app.boxes.db import api as db

ROOT = Path(__file__).resolve().parents[2]
HOST = os.environ.get("PGHOST", "127.0.0.1")
PORT = os.environ.get("PGPORT", "5432")
USER = os.environ.get("PGUSER", "postgres")
PASSWORD = os.environ["PGPASSWORD"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
PRE_013 = ["003_incidents", "004_chat_views", "005_alert_uniqueness", "006_ingestion_foundation", "007_event_source_identity",
           "008_ingestion_contract_conformance", "009_freshness_expectations", "010_data_gap_lifecycle", "011_source_liveness",
           "012_asset_state_shadow"]
BASE = ["db/init/anzma_schema.sql", "db/init/anzma_demo_seed.sql"]
KEY, OTHER_KEY ="k" * 40, "z" * 40
SECRET = json.dumps({"password": "Sup3r-Secret-Pw!"})


class BmsConnectionsSqlTests(unittest.TestCase):
    def setUp(self):
        self.database = f"anzma_bms_conn_{uuid4().hex[:10]}"
        self.admin = psycopg.connect(host=HOST, port=PORT, dbname="postgres", user=USER, password=PASSWORD, autocommit=True)
        self.admin.execute(f'CREATE DATABASE "{self.database}"')
        self.addCleanup(self.cleanup)
        boot = psycopg.connect(host=HOST, port=PORT, dbname=self.database, user=USER, password=PASSWORD, autocommit=True)
        for path in [*BASE, *(f"db/migrations/{name}.sql" for name in PRE_013)]:
            boot.execute((ROOT / path).read_text(encoding="utf-8"))
        boot.close()
        self.migrate()
        self.conn = psycopg.connect(host=HOST, port=PORT, dbname=self.database, user=USER, password=PASSWORD, row_factory=dict_row)
        self.cur = self.conn.cursor()

    def cleanup(self):
        try:
            self.conn.close()
        finally:
            self.admin.execute(f'DROP DATABASE IF EXISTS "{self.database}" WITH (FORCE)')
            self.admin.close()

    def migrate(self):
        env = {**os.environ, "PGDATABASE": self.database}
        args = [sys.executable, str(ROOT / "scripts/apply_migrations.py"), "--yes"]
        if HOST.strip().lower() in LOCAL_HOSTS:
            args += ["--allow-host-target", self.database]
        result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def make(self, name="Lab EBO", secret=SECRET, building_id=None):
        cid = db.insert_connection(self.cur, name=name, profile_id="ebo-ews", adapter_id="anzma.ebo-ews", vendor="Schneider Electric", product_model=None,
                                   building_id=building_id, settings={"base_url": "https://ebo.site.test", "user": "svc"}, secret_json=secret,
                                   key=KEY if secret else "", key_id="k1" if secret else "", user_id=None)
        self.conn.commit()
        return cid

    def test_migration_is_idempotent_and_schema_ready(self):
        self.assertTrue(db.connections_schema_ready(self.cur))
        again = self.migrate()
        self.assertNotIn("APPLIED 032", again.stdout)
        self.assertEqual(self.cur.execute("SELECT count(*) AS n FROM schema_migrations WHERE version='032_bms_connections'").fetchone()["n"], 1)

    def test_the_credential_is_encrypted_at_rest_and_only_the_right_key_reads_it(self):
        cid = self.make()
        raw = self.cur.execute("SELECT secret_ciphertext, secret_key_id, settings FROM bms_connections WHERE connection_id=%s::uuid", (cid,)).fetchone()
        self.assertNotIn(b"Sup3r", bytes(raw["secret_ciphertext"]))
        self.assertNotIn("Sup3r", json.dumps(raw["settings"]))
        self.assertEqual(raw["secret_key_id"], "k1")
        self.assertEqual(db.connection_secret(self.cur, cid, KEY), SECRET)
        with self.assertRaises(psycopg.Error):
            db.connection_secret(self.cur, cid, OTHER_KEY)
        self.conn.rollback()

    def test_the_safe_column_list_never_returns_the_ciphertext(self):
        cid = self.make()
        for row in (db.get_connection_row(self.cur, cid), db.list_connection_rows(self.cur, None)[0]):
            self.assertTrue(row["has_secret"])
            self.assertNotIn("secret_ciphertext", row)
            self.assertNotIn("Sup3r", json.dumps(row, default=str))

    def test_a_connection_without_credentials_and_the_both_or_neither_constraint(self):
        cid = self.make("BACnet", secret=None)
        self.assertFalse(db.get_connection_row(self.cur, cid)["has_secret"])
        with self.assertRaises(errors.CheckViolation):
            self.cur.execute("UPDATE bms_connections SET secret_key_id='k1' WHERE connection_id=%s::uuid", (cid,))
        self.conn.rollback()

    def test_names_are_unique_case_insensitively_and_constraints_hold(self):
        self.make("Lab EBO")
        self.assertTrue(db.name_taken(self.cur, " lab ebo "))
        with self.assertRaises(errors.UniqueViolation):
            self.make("LAB ebo")
        self.conn.rollback()
        with self.assertRaises(errors.CheckViolation):
            self.cur.execute("UPDATE bms_connections SET status='bogus'")
        self.conn.rollback()

    def test_update_keeps_the_secret_unless_replaced_and_resets_status_only_when_the_target_changes(self):
        cid = self.make()
        settings = {"base_url": "https://ebo.site.test", "user": "svc"}
        db.record_connection_status(self.cur, cid, status="authentication_failed", credentials_version=1)
        # a rename alone must not clear the failed-authentication state (the lock that protects the account)
        db.update_connection(self.cur, cid, name="Renamed", vendor=None, product_model=None, building_id=None, settings=settings,
                             replace_secret_json=None, key="", key_id="", credentials_changed=False, user_id=None)
        row = db.get_connection_row(self.cur, cid)
        self.assertEqual((row["name"], row["status"], row["config_version"], row["credentials_version"]), ("Renamed", "authentication_failed", 2, 1))
        self.assertEqual(db.connection_secret(self.cur, cid, KEY), SECRET)
        # a new credential resets the state, bumps credentials_version and replaces the secret
        db.update_connection(self.cur, cid, name="Renamed", vendor=None, product_model=None, building_id=None, settings=settings,
                             replace_secret_json=json.dumps({"password": "New"}), key=KEY, key_id="k1", credentials_changed=True, user_id=None)
        row = db.get_connection_row(self.cur, cid)
        self.assertEqual((row["status"], row["credentials_version"]), ("untested", 2))
        self.assertEqual(db.connection_secret(self.cur, cid, KEY), json.dumps({"password": "New"}))
        # a changed destination resets the state too
        db.record_connection_status(self.cur, cid, status="connected", credentials_version=2)
        db.update_connection(self.cur, cid, name="Renamed", vendor=None, product_model=None, building_id=None,
                             settings={**settings, "base_url": "https://other.test"}, replace_secret_json=None, key="", key_id="", credentials_changed=False, user_id=None)
        self.assertEqual(db.get_connection_row(self.cur, cid)["status"], "untested")

    def test_test_history_status_last_success_and_cascade_delete(self):
        cid = self.make()
        def result(status, ok):
            db.insert_test_result(self.cur, cid, status=status, ok=ok, category=None if ok else "network", code=None if ok else "TCP_TIMEOUT",
                                  failed_stage=None if ok else "tcp", warnings=[], stages=[{"id": "tcp", "status": "passed"}], duration_ms=12,
                                  config_version=1, credentials_version=1, user_id=None)
            db.record_connection_status(self.cur, cid, status=status, credentials_version=1)
        result("connected", True)
        success_at = db.get_connection_row(self.cur, cid)["last_success_at"]
        self.assertIsNotNone(success_at)
        result("connection_failed", False)
        row = db.get_connection_row(self.cur, cid)
        self.assertEqual((row["status"], row["last_success_at"]), ("connection_failed", success_at))        # a failure never moves last success
        for _ in range(25):
            result("connected", True)
        history = db.recent_test_rows(self.cur, cid)
        self.assertEqual(len(history), db.MAX_TEST_HISTORY)
        self.assertGreater(history[0]["test_id"], history[-1]["test_id"])
        self.assertEqual(db.last_test_row(self.cur, cid)["test_id"], history[0]["test_id"])
        self.assertTrue(db.delete_connection(self.cur, cid))
        self.assertEqual(self.cur.execute("SELECT count(*) AS n FROM bms_connection_tests").fetchone()["n"], 0)

    def test_every_status_a_test_can_produce_can_be_stored_including_connection_lost(self):
        cid = self.make()
        for status in ("connected", "connected_with_warnings", "connection_failed", "authentication_failed", "configuration_invalid", "connection_lost"):
            db.insert_test_result(self.cur, cid, status=status, ok=status.startswith("connected"), category=None, code=None, failed_stage=None,
                                  warnings=[], stages=[], duration_ms=1, config_version=1, credentials_version=1, user_id=None)
            db.record_connection_status(self.cur, cid, status=status, credentials_version=1)
        self.assertEqual({r["status"] for r in db.recent_test_rows(self.cur, cid)}, {"connected", "connected_with_warnings", "connection_failed",
                                                                                      "authentication_failed", "configuration_invalid", "connection_lost"})
        with self.assertRaises(errors.CheckViolation):
            db.insert_test_result(self.cur, cid, status="untested", ok=False, category=None, code=None, failed_stage=None, warnings=[], stages=[],
                                  duration_ms=1, config_version=1, credentials_version=1, user_id=None)
        self.conn.rollback()

    def test_audit_rows_hold_no_secret(self):
        cid = self.make()
        db.insert_connection_audit(self.cur, actor_user_id=None, actor_email="a@example.test", action="connection.created", connection_id=cid,
                                   detail={"profile_id": "ebo-ews", "has_secret": True})
        row = self.cur.execute("SELECT * FROM audit_log WHERE target_type='bms_connection'").fetchone()
        self.assertEqual(row["target_id"], cid)
        self.assertNotIn("Sup3r", json.dumps(row, default=str))


if __name__ == "__main__":
    unittest.main()
