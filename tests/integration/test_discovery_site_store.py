"""Migration 033 and the SQL of the merged tree on a disposable PostgreSQL: labels round trip, the label counts behind the one-building
rule, the item settings upsert and join, assigned numbers, placement and safety confirmation on both drivers."""
from __future__ import annotations

import secrets
import unittest
from pathlib import Path

from app.boxes.db import api as db_api
from app.boxes.discovery.api import RawNode, discovery_box
from tests.integration import test_discovery_store as store   # the module: its TestCase is not collected twice

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "033_discovery_labels.sql"


def node(ext, role, parent=None, **labels):
    full = {"role": role, "system": None, "category": None, "safety": None, "number": None, "vendor": None, **labels}
    return RawNode(ext, parent, "thing", ext, None, 1, True, full)


NODES = [node("b", "building"), node("f", "floor", "b", number="3"), node("d", "device", "f", system="BMS", safety=True),
         node("spare", "device", system="BMS")]


def db_api_has_system(box, source_id, run_id, system):
    conn = box.db.connection()
    try:
        with conn.cursor() as cur:
            return db_api.discovery_has_system(cur, source_id, False, run_id, system)
    finally:
        conn.close()


class DiscoverySiteStoreTests(unittest.TestCase):
    one = store.DiscoveryStoreTests.one

    @classmethod
    def setUpClass(cls):
        store.DiscoveryStoreTests.setUpClass.__func__(cls)

    def new_source(self):
        """(source_id, source_code) of a fresh data source, never reused."""
        code = f"disc-site-{secrets.token_hex(6)}"
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           VALUES (%s,%s,'vendor.conn','1.0.0') RETURNING source_id""", (code, self.building))
            sid = cur.fetchone()["source_id"]
            conn.commit()
        return sid, code

    def test_1_migration_is_applied_and_reapplying_it_is_harmless(self):
        conn = self.db.connection()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
        finally:
            conn.close()
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='033_discovery_labels'")["n"], 1)

    def test_2_labels_settings_and_tree_on_each_driver(self):
        for driver in store.DRIVERS:
            with self.subTest(driver=driver):
                sid, code = self.new_source()
                box = discovery_box(store._Db(driver))
                run = box.run_discovery_from_nodes(code, NODES)
                self.assertEqual({n.external_id: n.labels for n in box.latest_tree(code).nodes}, {n.external_id: n.labels for n in NODES})
                self.assertEqual(box.run_discovery_from_nodes(code, NODES).changed_count, 0)
                run = box.run_discovery_from_nodes(code, NODES)
                self.assertEqual(box.single_building_run(code), run.run_id)
                box.place_item(code, "spare", 1, site_sources=(code,), parent_external_id="f")
                box.place_item(code, "d", 1, site_sources=(code,), parent_external_id="f")
                box.confirm_safety(code, "d", 1)
                tree = box.site_tree((code,))
                self.assertEqual(tree["needs_placing"], [])
                floor = tree["buildings"][0]["floors"][0]
                self.assertEqual((floor["number"], floor["device_count"]), ("3", 2))
                self.assertEqual([d["safety_confirmed"] for s in floor["systems"] for d in s["devices"]], [True, False])
                row = self.one("SELECT * FROM discovery_item_settings WHERE source_id=%s AND external_id='d'", sid)
                self.assertEqual((row["parent_source_id"], row["parent_external_id"], row["safety_confirmed_by"], row["test_data"]),
                                 (sid, "f", 1, False))
                self.assertTrue(db_api_has_system(box, sid, run.run_id, "BMS"))
                self.assertFalse(db_api_has_system(box, sid, run.run_id, "Invented"))
                self.assertEqual(self.one("SELECT assigned_number FROM discovery_item_settings WHERE source_id=%s AND external_id='b'",
                                          sid)["assigned_number"], "1")
                self.assertEqual(self.one("""SELECT count(*) AS n FROM discovery_audit a JOIN discovery_runs r USING (run_id)
                                             WHERE r.source_id=%s AND a.action IN ('item_placed','safety_confirmed','numbers_assigned')""",
                                          sid)["n"], 4)

    def test_3_an_unlabelled_node_is_stored_as_sql_null_and_hides_the_source(self):
        _, code = self.new_source()
        box = discovery_box(self.db)
        box.run_discovery_from_nodes(code, [RawNode("a", None, "thing", "a", None, 0)])
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_tree_nodes WHERE labels IS NOT NULL AND external_id='a' "
                                  "AND run_id=(SELECT max(run_id) FROM discovery_runs)")["n"], 0)
        self.assertIsNone(box.single_building_run(code))
        self.assertTrue(callable(db_api.discovery_label_counts))


if __name__ == "__main__":
    unittest.main()
