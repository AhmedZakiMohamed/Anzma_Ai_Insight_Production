"""Migration 034 and ``sync_assets`` on a disposable PostgreSQL. Needs a database of its own (ANZMA_ASSET_SYNC_TESTS=1): live links
and runs are permanent. The test-data case runs first and is rolled back, so it depends on nothing the other tests leave."""
from __future__ import annotations

import os
import secrets
import threading
import unittest
from pathlib import Path

import psycopg
import psycopg.errors
import psycopg2
import psycopg2.errors

from app.boxes.db import api as db_api
from app.boxes.discovery.api import RawNode, discovery_box
from app.boxes.ingestion.api import IngestionError, asset_sync

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "034_asset_link_origin.sql"
DRIVERS = ("psycopg2", "psycopg")


class _Db:
    def __init__(self, driver=""):
        self.driver = driver

    def connection(self, **_):
        return db_api.connect(driver=self.driver) if self.driver else db_api.connect()


def device(ext, **over):
    return {"external_id": ext, "name": f"name {ext}", "asset_type": "AHU", "category": "HVAC", "building": "12", "floor": 3,
            "room": f"Plant {TAG}", **over}


class _Rolled:
    """One connection whose commits do nothing: everything written through it is rolled back by ``conn.rollback()``."""

    def __init__(self):
        self.conn = db_api.connect()

    def connection(self, **_):
        return self

    def cursor(self):
        return self.conn.cursor()

    def commit(self):
        pass

    def close(self):
        pass


def record_run(cur, source_id, test_data):
    db_api.insert_discovery_run(cur, source_id, dict.fromkeys(("nodes", "new", "returned", "changed", "missing", "gaps"), 0), True, test_data)


def add_source(cur):
    code = f"sync-{secrets.token_hex(6)}"
    cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                   SELECT %s, min(building_id), 'vendor.conn', '1.0.0' FROM buildings RETURNING source_id""", (code,))
    return cur.fetchone()["source_id"], code


TAG = secrets.token_hex(4)


@unittest.skipUnless(os.getenv("ANZMA_ASSET_SYNC_TESTS") == "1", "needs its own disposable database (ANZMA_ASSET_SYNC_TESTS=1)")
class AssetSyncStoreTests(unittest.TestCase):
    def rows(self, sql, *params):
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def new_source(self, live_run=True):
        with db_api.connect() as conn, conn.cursor() as cur:
            sid, code = add_source(cur)
            if live_run:
                record_run(cur, sid, False)
            conn.commit()
        return sid, code

    def linked(self, sid):
        return self.rows("""SELECT x.external_id, x.origin, a.asset_code, a.name, l.name AS location, l.floor, st.code AS category
                            FROM asset_external_ids x JOIN assets a USING (asset_id) JOIN locations l USING (location_id)
                            JOIN system_types st USING (system_type_id) WHERE x.source_id = %s ORDER BY x.external_id""", sid)

    def test_1_migration_is_applied_rerunnable_and_checked(self):
        conn = db_api.connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
                with self.assertRaises((psycopg2.errors.CheckViolation, psycopg.errors.CheckViolation)):
                    cur.execute("""INSERT INTO asset_external_ids (source_id, external_id, asset_id, origin)
                                   SELECT %s, 'x', min(asset_id), 'other' FROM assets""", (self.new_source(live_run=False)[0],))
        finally:
            conn.close()
        self.assertEqual(self.rows("SELECT count(*) AS n FROM schema_migrations WHERE version='034_asset_link_origin'")[0]["n"], 1)
        self.assertEqual(self.rows("SELECT count(*) AS n FROM asset_external_ids WHERE origin <> 'manual'")[0]["n"], 0)

    def test_2_test_data_needs_its_own_run_and_is_marked(self):
        db = _Rolled()
        try:
            box = asset_sync(db)
            with db.cursor() as cur:
                sid, code = add_source(cur)
                _, other = add_source(cur)
            with self.assertRaises(IngestionError) as err:
                box.sync_assets(code, [device("t")], test_data=True)
            self.assertEqual(err.exception.code, "NO_MATCHING_RUN")
            with db.cursor() as cur:
                record_run(cur, sid, True)
            self.assertEqual(box.sync_assets(code, [device("t")], test_data=True)["counts"]["created"], 1)
            with db.cursor() as cur:
                cur.execute("SELECT origin FROM asset_external_ids WHERE source_id = %s", (sid,))
                self.assertEqual([r["origin"] for r in cur.fetchall()], ["discovery_test"])
            with self.assertRaises(IngestionError) as err:
                box.sync_assets(other, [device("live")], test_data=False)
            self.assertEqual(err.exception.code, "TEST_DATA_PRESENT")
        finally:
            db.conn.rollback()
            db.conn.close()

    def test_3_create_repeat_rename_move_on_each_driver(self):
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                sid, code = self.new_source()
                box = asset_sync(_Db(driver))
                self.assertEqual(box.sync_assets(code, [device("a"), device("b")], test_data=False, user_id=1)["counts"]["created"], 2)
                self.assertEqual(box.sync_assets(code, [device("a"), device("b")], test_data=False)["counts"]["unchanged"], 2)
                out = box.sync_assets(code, [device("a", name="renamed", floor=4), device("b", category="CCTV")], test_data=False)["counts"]
                self.assertEqual((out["renamed"], out["moved"], out["category_changed"]), (1, 1, 1))
                a, b = self.linked(sid)
                self.assertEqual((a["origin"], a["name"], a["location"], a["floor"]), ("discovery", "renamed", f"B12 / F4 / Plant {TAG}", 4))
                self.assertEqual(b["category"], "HVAC")
                audit = self.rows("SELECT actor_user_id, details FROM connector_setup_audit WHERE source_id=%s ORDER BY audit_id", sid)
                self.assertEqual([(r["details"]["created"], r["details"]["renamed"], r["details"]["moved"]) for r in audit],
                                 [(2, 0, 0), (0, 1, 1)])
                self.assertEqual((audit[0]["actor_user_id"], audit[0]["details"]["user_id"]), (None, 1))

    def test_4_two_concurrent_calls_create_each_device_once(self):
        sid, code = self.new_source()
        devices = [device(f"c{i}") for i in range(20)]
        results, errors = [], []

        def run():
            try:
                results.append(asset_sync(_Db()).sync_assets(code, devices, test_data=False)["counts"])
            except Exception as exc:   # reported by the assert below
                errors.append(repr(exc))

        threads = [threading.Thread(target=run) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(r["created"] for r in results), [0, 20])
        self.assertEqual(len(self.linked(sid)), 20)

    def test_5_test_data_is_refused_once_there_is_live_data(self):
        sid, code = self.new_source(live_run=False)
        with db_api.connect() as conn, conn.cursor() as cur:
            record_run(cur, sid, True)
            conn.commit()
        with self.assertRaises(IngestionError) as err:
            asset_sync(_Db()).sync_assets(code, [device("t")], test_data=True)
        self.assertEqual(err.exception.code, "LIVE_DATA_PRESENT")
        self.assertEqual(self.linked(sid), [])

    def test_6_an_existing_asset_code_is_not_duplicated_and_a_held_lock_times_out(self):
        sid, code = self.new_source()
        existing = self.rows("""SELECT a.asset_code FROM assets a JOIN locations l USING (location_id)
                                WHERE l.building_id = (SELECT min(building_id) FROM buildings) LIMIT 1""")[0]["asset_code"]
        out = asset_sync(_Db()).sync_assets(code, [device(existing)], test_data=False)["devices"]
        self.assertEqual((out[0]["outcome"], out[0]["reason"]), ("refused", "asset_code_exists"))
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                holder = db_api.connect()
                try:
                    with holder.cursor() as cur:
                        cur.execute("LOCK TABLE asset_external_ids IN SHARE ROW EXCLUSIVE MODE")
                    with self.assertRaises(IngestionError) as err:
                        asset_sync(_Db(driver)).sync_assets(code, [device("locked")], test_data=False)
                    self.assertEqual((err.exception.code, err.exception.retryable), ("SERVICE_UNAVAILABLE", True))
                finally:
                    holder.rollback()
                    holder.close()
        self.assertEqual(self.linked(sid), [])
