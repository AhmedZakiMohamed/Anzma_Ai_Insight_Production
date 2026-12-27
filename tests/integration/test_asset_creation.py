"""Charts stage 3 on a disposable PostgreSQL: empty to assets through the real discovery path (reference connector walk, trusted
store, discovery run, qualify, asset sync), twice. Needs a database of its own (ANZMA_ASSET_CREATE_TESTS=1): the data is test data, so
no live discovery run may exist in it, and links are permanent."""
from __future__ import annotations

import os
import secrets
import threading
import time
import unittest
import unittest.mock
from http.server import ThreadingHTTPServer

from app.boxes.db import api as db_api
from app.boxes.discovery.api import discovery_box
from app.boxes.ingestion.api import asset_sync, trusted_inventory_store
from connectors.reference_rest import server
from connectors.reference_rest.registration import registration
from connectors.runtime.config import InMemorySecretStore, InstanceConfig
from connectors.runtime.discovery import Discoverer
from connectors.runtime.lifecycle import Instance
from scripts.preview_assets import preview

CREATED = ["ahu-03", "bms-ahu", "bms-smoke", "bms-stat", "camera-02", "door-north-01", "door-south-01", "switch-02"]
TABLES = ("locations", "assets", "asset_external_ids", "connector_setup_audit")


class _Db:
    """What the app uses for the operational routes: psycopg2."""

    def connection(self, **_):
        return db_api.connect(driver="psycopg2")


@unittest.skipUnless(os.getenv("ANZMA_ASSET_CREATE_TESTS") == "1", "needs its own disposable database (ANZMA_ASSET_CREATE_TESTS=1)")
class AssetCreationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.code = _Db(), f"create-{secrets.token_hex(6)}"
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           SELECT %s, min(building_id), 'anzma.reference-rest', '1.0.0' FROM buildings RETURNING source_id""", (cls.code,))
            cls.source_id = cur.fetchone()["source_id"]
            cls.other = f"create-other-{secrets.token_hex(6)}"   # a second source of the same building, never discovered
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           SELECT %s, building_id, 'vendor.conn', '1.0.0' FROM data_sources WHERE source_id = %s""", (cls.other, cls.source_id))
            conn.commit()
        env = unittest.mock.patch.dict(os.environ, {"REFERENCE_API_TOKEN": "local-test-secret"})
        env.start()
        cls.addClassCleanup(env.stop)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        cls.addClassCleanup(httpd.server_close)
        cls.addClassCleanup(httpd.shutdown)
        instance = Instance(InstanceConfig("ref-1", "anzma.reference-rest", {"base_url": f"http://127.0.0.1:{httpd.server_port}"},
                                           {"token": "k"}, source_code=cls.code, simulator=True),
                            registration(), InMemorySecretStore({"k": "local-test-secret"}))
        instance.start()

        class Gateway:
            def discover(self, instance_id):
                return Discoverer(600).discover(instance)

        cls.gateway = Gateway()

    def box(self, *, create):
        return discovery_box(self.db, inventory_store=trusted_inventory_store(self.db), gateway=self.gateway,
                             source_map=((self.code, "ref-1", "anzma.reference-rest"),), accept_test_data=True,
                             asset_sync=asset_sync(self.db) if create else None)

    def rows(self, sql, *params):
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def totals(self):
        return {t: self.rows(f"SELECT count(*) AS n FROM {t}")[0]["n"] for t in TABLES}

    def linked(self):
        return self.rows("""SELECT x.external_id, x.origin, x.asset_id, a.name, a.location_id FROM asset_external_ids x
                            JOIN assets a USING (asset_id) WHERE x.source_id = %s ORDER BY x.external_id""", self.source_id)

    def test_0_the_sources_of_a_building_are_found(self):
        for code in (self.code, self.other):
            with db_api.connect() as conn, conn.cursor() as cur:
                found = db_api.building_source_codes(cur, code)
            self.assertLessEqual({self.code, self.other}, set(found))
            self.assertEqual(found, sorted(found))

    def test_1_switch_off_and_preview_write_nothing(self):
        empty = self.totals()
        self.assertEqual(self.box(create=False).discover_now(self.code).test_data, True)
        for driver in ("psycopg2", "psycopg"):
            with self.subTest(driver=driver), unittest.mock.patch.dict(os.environ, {"ANZMA_DRIVER": driver}):
                report = preview(self.code, accept_test_data=True)
                mine = [d for d in report["devices"] if d["source_code"] == self.code]
                self.assertEqual(sorted(d["external_id"] for d in mine if d["outcome"] == "created"), CREATED)
                self.assertEqual([(d["external_id"], d["reason"]) for d in mine if d["outcome"] != "created"], [("bms-spare", "no_category")])
        self.assertEqual((self.totals(), self.linked()), (empty, []))

    def test_2_a_held_lock_leaves_the_run_stored_and_creates_nothing(self):
        before, runs = self.totals(), self.rows("SELECT count(*) AS n FROM discovery_runs")[0]["n"]
        holder = db_api.connect()
        try:
            with holder.cursor() as cur:
                cur.execute("LOCK TABLE asset_external_ids IN SHARE ROW EXCLUSIVE MODE")
            started = time.monotonic()
            self.box(create=True).discover_now(self.code)
            self.assertLess(time.monotonic() - started, 30)
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(self.rows("SELECT count(*) AS n FROM discovery_runs")[0]["n"], runs + 1)
        self.assertEqual(self.totals(), before)

    def test_3_from_empty_to_assets_and_a_second_run_changes_nothing(self):
        box, before = self.box(create=True), self.totals()
        self.assertEqual(self.linked(), [])
        box.discover_now(self.code)
        first = self.linked()
        self.assertEqual([(r["external_id"], r["origin"]) for r in first], [(e, "discovery_test") for e in CREATED])
        after = self.totals()
        self.assertEqual((after["assets"] - before["assets"], after["connector_setup_audit"] - before["connector_setup_audit"]), (8, 1))
        box.discover_now(self.code)
        self.assertEqual((self.linked(), self.totals()), (first, after))


if __name__ == "__main__":
    unittest.main()
