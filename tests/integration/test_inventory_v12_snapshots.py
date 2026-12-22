"""inventory/1.2 (raw tree) on a disposable PostgreSQL (migration 028): the real Ingestion box over the real tables, then the
Discovery box reading the stored raw tree. NOT RUN by the author of this file (no database was allowed): run it with
``bash scripts/test/run_integration.sh`` when the owner says so."""
from __future__ import annotations

import secrets
import unittest
import unittest.mock
from pathlib import Path

import psycopg
import psycopg2.errors

from app.boxes.db import api as db_api
from app.boxes.discovery.api import discovery_box
from app.boxes.ingestion.impl import inventory as inv
from tests.integration.test_inventory_snapshots import InventorySnapshotTests as _Base, snapshot as snapshot11

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "028_inventory_v12_raw_tree.sql"
CHECK_VIOLATIONS = (psycopg2.errors.CheckViolation, psycopg.errors.CheckViolation)


def node(ext, typ, parent, holds):
    return {"external_id": ext, "asset_type": typ, "name": ext, "parent_external_id": parent, "location": None,
            "metadata": None, "holds_points": holds}


def snapshot12(source, *, snapshot_id):
    b = snapshot11(source, snapshot_id=snapshot_id, generated_at="2026-12-17T10:00:00Z", n_assets=0)
    b.update(contract_version="inventory/1.2", evidence_digest=b["evidence_digest"],
             assets=[node("00/S", "server", None, False), node("00/S/Folder", "folder", "00/S", False),
                     node("00/S/Dev", "device", "00/S", True)],
             points=[{"external_id": "01/S/Dev/T", "asset_external_id": "00/S/Dev", "data_type": "float", "name": None,
                      "unit": None, "metadata": None}])
    b["content_hash"] = inv.content_hash(b)
    return b


class InventoryV12Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _Base.setUpClass.__func__(cls)          # a disposable source with an ingest:inventory key
        cls.discovery = discovery_box(cls.db, accept_test_data=True)   # these tests read lab data, so the switch is on

    def one(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def test_1_migration_028_is_applied_and_reapplying_it_is_harmless(self):
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='028_inventory_v12_raw_tree'")["n"], 1)
        self.assertEqual(self.one("""SELECT count(*) AS n FROM information_schema.columns WHERE table_name='inventory_snapshot_assets'
                                     AND column_name='holds_points'""")["n"], 1)
        conn = self.db.connection()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
                cur.execute(MIGRATION.with_name("031_inventory_v13_labels.sql").read_text(encoding="utf-8"))   # 028 narrows the version CHECK again
        finally:
            conn.close()
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='028_inventory_v12_raw_tree'")["n"], 1)

    def test_2_a_1_2_snapshot_is_stored_with_holds_points_and_1_1_keeps_null(self):
        out = self.box.submit_inventory_snapshot(self.auth, snapshot12(self.source_code, snapshot_id="raw-1"))
        self.assertFalse(out.replay)
        rows = {r["external_id"]: r["holds_points"] for r in self._assets("raw-1")}
        self.assertEqual(rows, {"00/S": False, "00/S/Folder": False, "00/S/Dev": True})
        self.assertEqual(self.one("SELECT contract_version AS v FROM inventory_snapshots WHERE source_id=%s AND snapshot_id='raw-1'",
                                  self.source_id)["v"], "inventory/1.2")
        self.box.submit_inventory_snapshot(self.auth, snapshot11(self.source_code, snapshot_id="old-1", generated_at="2026-12-16T10:00:00Z"))
        self.assertTrue(all(r["holds_points"] is None for r in self._assets("old-1")))
        self.assertTrue(self.box.submit_inventory_snapshot(self.auth, snapshot12(self.source_code, snapshot_id="raw-1")).replay)

    def _assets(self, snapshot_id):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("""SELECT a.external_id, a.holds_points FROM inventory_snapshot_assets a JOIN inventory_snapshots s USING (snapshot_pk)
                           WHERE s.source_id=%s AND s.snapshot_id=%s""", (self.source_id, snapshot_id))
            return cur.fetchall()

    def test_2b_a_1_3_snapshot_is_stored_with_its_labels(self):
        body = snapshot12(self.source_code, snapshot_id="labels-1")
        for a in body["assets"]:
            a.update(role="other", system=None, category=None, safety=None, number=None, vendor=None)
        body["assets"][2].update(role="device", system="BMS", category="HVAC", safety=False, number="7", vendor="Acme")
        body["contract_version"] = "inventory/1.3"
        body["content_hash"] = inv.content_hash(body)
        self.assertFalse(self.box.submit_inventory_snapshot(self.auth, body).replay)
        row = self.one("""SELECT a.role, a.system, a.category, a.safety, a.number, a.vendor, s.contract_version FROM inventory_snapshot_assets a
                          JOIN inventory_snapshots s USING (snapshot_pk) WHERE s.source_id=%s AND s.snapshot_id='labels-1'
                          AND a.external_id='00/S/Dev'""", self.source_id)
        self.assertEqual(tuple(row[k] for k in ("role", "system", "category", "safety", "number", "vendor", "contract_version")),
                         ("device", "BMS", "HVAC", False, "7", "Acme", "inventory/1.3"))

    def test_3_the_schema_refuses_an_unknown_contract_version(self):
        with self.db.connection() as conn, conn.cursor() as cur:
            with self.assertRaises(CHECK_VIOLATIONS):
                cur.execute("""INSERT INTO inventory_snapshots (source_id, snapshot_id, contract_version, connector_id,
                                   connector_version, generated_at, evidence_origin, scope, complete, local_coverage, site_coverage,
                                   content_hash, asset_count, point_count, authority, authority_reason)
                               VALUES (%s,'bad-version','inventory/1.9','c','1.0.0',now(),'lab_restored_backup','local_server',false,
                                       'incomplete','not_assessed',%s,0,0,'observed','x')""", (self.source_id, "sha256:" + "0" * 64))
            conn.rollback()

    def test_4_discovery_reads_the_stored_raw_tree_and_the_folder_is_a_no_data_gap(self):
        self.box.submit_inventory_snapshot(self.auth, snapshot12(self.source_code, snapshot_id="raw-2"))
        run = self.discovery.run_discovery_from_inventory(self.source_code, evidence_origin="lab_restored_backup")
        tree = {n.external_id: n for n in self.discovery.latest_tree(self.source_code).nodes}
        self.assertEqual(run.node_count, len(tree))
        self.assertIn("no_data", tree["00/S/Folder"].gap_reasons)
        self.assertEqual(tree["00/S/Folder"].parent_external_id, "00/S")
        self.assertNotIn("no_data", tree["00/S/Dev"].gap_reasons)

    def test_5_a_walk_of_the_reference_source_reaches_discovery_only_with_the_test_data_switch(self):
        import os
        import threading
        from http.server import ThreadingHTTPServer

        from app.boxes.discovery.errors import DiscoveryError
        from app.boxes.ingestion.api import trusted_inventory_store
        from connectors.reference_rest import server
        from connectors.reference_rest.registration import registration
        from connectors.runtime.config import InMemorySecretStore, InstanceConfig
        from connectors.runtime.discovery import Discoverer
        from connectors.runtime.lifecycle import Instance

        with unittest.mock.patch.dict(os.environ, {"REFERENCE_API_TOKEN": "local-test-secret"}):
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                instance = Instance(InstanceConfig("ref-1", "anzma.reference-rest", {"base_url": f"http://127.0.0.1:{httpd.server_port}"},
                                                   {"token": "k"}, source_code=self.source_code, simulator=True),
                                    registration(), InMemorySecretStore({"k": "local-test-secret"}))
                instance.start()
                walked = Discoverer(600).discover(instance)
            finally:
                httpd.shutdown()
                httpd.server_close()

        class Gateway:
            def discover(self, instance_id):
                return walked

        def box(**kw):
            return discovery_box(self.db, inventory_store=trusted_inventory_store(self.db), gateway=Gateway(),
                                 source_map=((self.source_code, "ref-1", "anzma.reference-rest"),), **kw)

        with self.assertRaises(DiscoveryError):
            box().discover_now(self.source_code)
        run = box(accept_test_data=True).discover_now(self.source_code)
        self.assertEqual((run.node_count, run.test_data), (8, True))
        on, off = box(accept_test_data=True), box()
        on.classify_latest(self.source_code)
        self.assertTrue(on.latest_tree(self.source_code).run.test_data)
        self.assertEqual(on.latest_classification(self.source_code).run_id, run.run_id)
        for call in (off.latest_tree, off.proposals, off.latest_classification):   # switch off: test runs are not served
            with self.assertRaises(DiscoveryError):
                call(self.source_code)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_runs WHERE source_id=%s AND NOT test_data", self.source_id)["n"], 0)
        stored = self.one("""SELECT count(*) FILTER (WHERE a.role='device') AS devices, min(s.evidence_origin) AS origin
                             FROM inventory_snapshot_assets a JOIN inventory_snapshots s USING (snapshot_pk)
                             WHERE s.source_id=%s AND s.snapshot_id=%s""", self.source_id, walked["snapshot_id"])
        self.assertEqual((stored["devices"], stored["origin"]), (4, "lab_restored_backup"))


if __name__ == "__main__":
    unittest.main()
