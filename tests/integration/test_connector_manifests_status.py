"""G2 on a disposable PostgreSQL (migration 026): the real Ingestion box over the real tables.

Covers: manifest registration (stored once, replay, conflict, scope), the read-only status and mapping review with building
scope applied in SQL, mapped / unmapped counts from the latest inventory snapshot, and that no secret column is ever returned."""
from __future__ import annotations

import hashlib
import json
import secrets
import unittest
from pathlib import Path

from app.boxes.db import api as db_api
from app.boxes.ingestion.api import IngestionError, ingestion_box, register_manifest_on
from app.boxes.ingestion.impl import inventory as inv

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = json.loads((ROOT / "connectors" / "reference_rest" / "manifest.json").read_text(encoding="utf-8"))


class _Limiter:
    def retry_after(self, key):
        return None


class _Db:
    def connection(self, **_):
        return db_api.connect()


def _snapshot(source, snapshot_id):
    assets = [{"external_id": f"A{i}", "asset_type": "device", "name": f"n{i}", "parent_external_id": None, "location": None,
               "metadata": None} for i in range(3)]
    points = [{"external_id": f"P{i}", "asset_external_id": f"A{i}", "data_type": "float", "name": f"p{i}", "unit": "C",
               "metadata": {"vendor_note": "x"}} for i in range(3)]
    b = {"contract_version": "inventory/1.1", "snapshot_id": snapshot_id, "source_code": source, "connector_id": "vendor.conn",
         "connector_version": "1.0.0", "generated_at": "2026-12-14T10:00:00Z", "complete": True, "blocking_issues": [],
         "assets": assets, "points": points, "evidence_origin": "live_customer_site", "scope": "local_server",
         "coverage": {"local": "complete", "site": "not_assessed"}, "evidence_digest": None}
    b["content_hash"] = inv.content_hash(b)
    return b


class ConnectorManifestsStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.tag = _Db(), secrets.token_hex(4)
        cls.box = ingestion_box(cls.db, _Limiter())
        with cls.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT building_id, building_code FROM buildings WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 2")
            (cls.b1, cls.code1), (cls.b2, cls.code2) = [(r["building_id"], r["building_code"]) for r in cur.fetchall()]
            cls.sources, cls.auth = {}, {}
            for building in (cls.b1, cls.b2):
                code = f"g2-it-{cls.tag}-{building}"
                prefix = secrets.token_hex(6)
                token = f"azk_{prefix}_{secrets.token_urlsafe(30)}"
                cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                               VALUES (%s,%s,%s,'0.1.0') RETURNING source_id""", (code, building, REFERENCE["id"]))
                sid = cur.fetchone()["source_id"]
                cur.execute("""INSERT INTO source_credentials (source_id, key_prefix, key_hash, scopes)
                               VALUES (%s,%s,%s,ARRAY['ingest:manifest','ingest:inventory'])""",
                            (sid, prefix, hashlib.sha256(token.encode()).hexdigest()))
                cls.sources[building], cls.auth[building] = (sid, code), f"Bearer {token}"
            # A0 of the first source is mapped to an asset in that building
            cur.execute("""SELECT a.asset_id FROM assets a JOIN locations l USING (location_id) WHERE l.building_id=%s
                           ORDER BY a.asset_id LIMIT 1""", (cls.b1,))
            asset = cur.fetchone()["asset_id"]
            cur.execute("INSERT INTO asset_external_ids (source_id, external_id, asset_id) VALUES (%s,'A0',%s)",
                        (cls.sources[cls.b1][0], asset))
            conn.commit()
        for building in (cls.b1, cls.b2):
            cls.box.submit_inventory_snapshot(cls.auth[building], _snapshot(cls.sources[building][1], f"snap-{cls.tag}"))

    def test_1_manifest_is_stored_once_replayed_and_never_overwritten(self):
        manifest = {**REFERENCE, "id": f"it.g2-{self.tag}"}
        first = self.box.register_manifest(self.auth[self.b1], manifest)
        self.assertFalse(first.replay)
        self.assertTrue(self.box.register_manifest(self.auth[self.b1], manifest).replay)
        with self.assertRaises(IngestionError) as clash:
            self.box.register_manifest(self.auth[self.b1], {**manifest, "capabilities": ["history.events", "history.read"]})
        self.assertEqual((clash.exception.status, clash.exception.code), (409, "MANIFEST_VERSION_CONFLICT"))
        self.assertEqual(self.box.get_manifest(manifest["id"])["capabilities"], ["history.events"])
        with self.assertRaises(IngestionError) as missing:
            self.box.get_manifest("it.no-such-adapter")
        self.assertEqual(missing.exception.code, "MANIFEST_NOT_REGISTERED")

    def test_2_provisioning_entry_needs_no_key(self):
        with self.db.connection() as conn, conn.cursor() as cur:
            out = register_manifest_on(cur, {**REFERENCE, "id": f"it.prov-{self.tag}"})
            conn.commit()
        self.assertFalse(out.replay)

    def test_3_a_key_without_the_manifest_scope_is_refused(self):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE source_credentials SET scopes=ARRAY['ingest:telemetry'] WHERE source_id=%s", (self.sources[self.b2][0],))
            conn.commit()
        try:
            with self.assertRaises(IngestionError) as err:
                self.box.register_manifest(self.auth[self.b2], dict(REFERENCE))
            self.assertEqual((err.exception.status, err.exception.code), (403, "SCOPE_DENIED"))
        finally:
            with self.db.connection() as conn, conn.cursor() as cur:
                cur.execute("UPDATE source_credentials SET scopes=ARRAY['ingest:manifest','ingest:inventory'] WHERE source_id=%s",
                            (self.sources[self.b2][0],))
                conn.commit()

    def test_4_status_is_filtered_by_building_in_sql(self):
        mine = {s["source_code"] for s in self.box.source_status(building_ids=frozenset({self.b1}))}
        self.assertIn(self.sources[self.b1][1], mine)
        self.assertNotIn(self.sources[self.b2][1], mine)
        self.assertEqual(self.box.source_status(building_ids=frozenset()), [])
        everyone = {s["source_code"] for s in self.box.source_status(building_ids=None)}
        self.assertTrue({self.sources[self.b1][1], self.sources[self.b2][1]} <= everyone)

    def test_5_counts_come_from_the_latest_snapshot_and_the_device_mapping(self):
        (row,) = self.box.source_status(building_ids=None, source_code=self.sources[self.b1][1])
        live = row["inventory"]["live_customer_site"]
        self.assertEqual(live["assets"], {"total": 3, "mapped": 1, "unmapped": 2})
        self.assertEqual(live["points"], {"total": 3, "mapped": 1, "unmapped": 2})
        self.assertEqual(row["building_code"], self.code1)
        self.assertNotIn("last_error", row)

    def test_6_mapping_review_lists_mapped_and_unmapped_points_without_metadata(self):
        out = self.box.mapping_review(self.sources[self.b1][1], building_ids=frozenset({self.b1}))
        by_id = {i["point_id"]: i for i in out["items"]}
        self.assertTrue(by_id["P0"]["mapped"] and by_id["P0"]["device"]["asset_code"])
        self.assertFalse(by_id["P1"]["mapped"] or by_id["P2"]["mapped"])
        only = self.box.mapping_review(self.sources[self.b1][1], building_ids=None, status="unmapped")
        self.assertEqual([i["point_id"] for i in only["items"]], ["P1", "P2"])
        self.assertNotIn("vendor_note", json.dumps(out))
        with self.assertRaises(IngestionError) as err:   # another building's source is "not found", exactly like an unknown one
            self.box.mapping_review(self.sources[self.b2][1], building_ids=frozenset({self.b1}))
        self.assertEqual((err.exception.status, err.exception.code), (404, "SOURCE_NOT_FOUND"))

    def test_7_the_review_wrote_nothing(self):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM asset_external_ids WHERE source_id=%s", (self.sources[self.b1][0],))
            self.assertEqual(cur.fetchone()["n"], 1)


if __name__ == "__main__":
    unittest.main()
