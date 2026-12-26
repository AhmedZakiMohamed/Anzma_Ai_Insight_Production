"""Charts stage 4 on a disposable PostgreSQL: events sent before any asset exists are refused, discovery creates the assets, and the
records appear once through the normal checks. Needs a database of its own (ANZMA_REPLAY_TESTS=1): test data, permanent links."""
from __future__ import annotations

import os
import secrets
import threading
import unittest
import unittest.mock
import uuid
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

from app.boxes.alerts.impl import asset_state, freshness
from app.boxes.db import api as db_api
from app.boxes.discovery.api import discovery_box
from app.boxes.identity.api import InMemoryTokenBucket
from app.boxes.config.api import load_settings
from app.boxes.ingestion.api import asset_sync, ingestion_box, trusted_inventory_store
from connectors.reference_rest import server
from connectors.reference_rest.registration import registration
from connectors.runtime.config import InMemorySecretStore, InstanceConfig
from connectors.runtime.discovery import Discoverer
from connectors.runtime.lifecycle import Instance
from scripts.ingestion_admin import issue_key
from scripts.preview_assets import preview

NOW = datetime.now(timezone.utc).replace(microsecond=0)
FACTS = ("event_records", "telemetry_records", "equipment_state_records")
BOOKKEEPING = ("ingestion_batches", "ingestion_rejections", "ingestion_rejection_replays")
GOOD = [("door-north-01", "DOOR_OPENED"), ("door-south-01", "DOOR_OPENED"), ("ahu-03", "OFFLINE_START"),
        ("camera-02", "CAMERA_OFFLINE"), ("switch-02", "LINK_DOWN")]


class _Db:
    def connection(self, **_):
        return db_api.connect(driver="psycopg2")


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def event(external_id, event_type, event_id, days_ago=1):
    return {"record_type": "event", "asset": {"external_id": external_id}, "event_type": event_type,
            "source_event_id": event_id, "observed_at": stamp(NOW - timedelta(days=days_ago))}


@unittest.skipUnless(os.getenv("ANZMA_REPLAY_TESTS") == "1", "needs its own disposable database (ANZMA_REPLAY_TESTS=1)")
class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.code = _Db(), f"replay-{secrets.token_hex(6)}"
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           SELECT %s, building_id, 'anzma.reference-rest', '1.0.0' FROM buildings
                           WHERE building_code IS NOT NULL ORDER BY building_id LIMIT 1 RETURNING source_id, building_id""", (cls.code,))
            row = cur.fetchone()
            cls.source_id = row["source_id"]
            cur.execute("SELECT building_code FROM buildings WHERE building_id = %s", (row["building_id"],))
            cls.building = cur.fetchone()["building_code"]
            cls.key = issue_key(cur, cls.source_id)[0]
            cur.execute("SELECT unit FROM metric_types WHERE name = 'temperature'")
            cls.unit = cur.fetchone()["unit"]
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

    def box(self, sync):
        return discovery_box(self.db, inventory_store=trusted_inventory_store(self.db), gateway=self.gateway,
                             source_map=((self.code, "ref-1", "anzma.reference-rest"),), accept_test_data=True, asset_sync=sync)

    def send(self, records):
        ingest = ingestion_box(self.db, InMemoryTokenBucket(load_settings({}).rate_limit.ingest))
        batch_id = str(uuid.uuid4())
        body = {"contract_version": "1.0", "batch_id": batch_id, "sent_at": stamp(NOW), "building_code": self.building,
                "delivery_mode": "LIVE", "records": records,
                "source": {"source_code": self.code, "connector": {"name": "anzma.reference-rest", "version": "1.0.0"},
                           "connector_status": {"buffered_records": 0}}}
        return ingest.ingest_batch(f"Bearer {self.key}", body, batch_id=batch_id).result

    def rows(self, sql, *params):
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def totals(self):
        return {t: self.rows(f"SELECT count(*) AS n FROM {t}")[0]["n"] for t in FACTS + BOOKKEEPING}

    def health_columns(self):
        return self.rows("SELECT last_received_at, last_success_at, last_error_at, last_error FROM data_sources WHERE source_id = %s",
                         self.source_id)

    def connector_status(self):
        """(status, delivery mode) as the two Alerts reads see them: asset state evidence and source liveness. Nothing is kept."""
        conn = db_api.connect()
        try:
            asset = self.rows("SELECT asset_id FROM asset_external_ids WHERE source_id = %s AND external_id = 'ahu-03'",
                              self.source_id)[0]["asset_id"]
            latest = next(s for s in asset_state._evidence(conn, asset)[1]["sources"] if s["source_id"] == self.source_id)
            with conn.cursor() as cur:
                freshness._evaluate_source_liveness(cur, NOW, freshness.SourceLivenessConfig())
                cur.execute("SELECT connector_status FROM source_liveness_current WHERE source_id = %s", (self.source_id,))
                liveness = cur.fetchone()["connector_status"]
            return (latest["connector_status"], latest["delivery_mode"]), liveness
        finally:
            conn.rollback()
            conn.close()

    def test_refused_records_appear_once_after_discovery(self):
        early = [event(ext, kind, f"early-{ext}") for ext, kind in GOOD]
        others = [
            {"record_type": "telemetry", "asset": {"external_id": "ahu-03"}, "metric_code": "temperature", "value": 21.5,
             "unit": self.unit, "observed_at": stamp(NOW - timedelta(hours=2))},
            {"record_type": "state", "asset": {"external_id": "ahu-03"}, "reported_state": "RUNNING",
             "observed_at": stamp(NOW - timedelta(hours=1))},
            {"record_type": "telemetry", "asset": {"external_id": "ahu-03"}, "metric_code": "temperature", "value": 21.5,
             "unit": "wrong", "observed_at": stamp(NOW - timedelta(hours=3))},
            event("switch-02", "DOOR_OPENED", "incompatible"),
            event("door-north-01", "DOOR_OPENED", "too-old", days_ago=100),
        ]
        self.assertEqual(self.send(early + others)["status"], "REJECTED")
        self.assertEqual(self.send(early)["status"], "REJECTED")   # the same records again, in a new batch
        # older than the limit today, within it when Core first received it, 60 days ago
        old = event("camera-02", "CAMERA_ONLINE", "old-in-time", days_ago=120)
        first_receipt = NOW - timedelta(days=60)
        batch_id = self.send([old])["batch_id"]
        with db_api.connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE ingestion_batches SET received_at = %s WHERE batch_id = %s", (first_receipt, batch_id))
            conn.commit()
        self.send([old])   # sent again now: the age still counts from the first receipt
        before, health = self.totals(), self.health_columns()

        class NoReplay:   # assets are created; the records stay, for the two concurrent replays below
            def __init__(self, sync):
                self.sync_assets = sync.sync_assets

            def replay_unresolved(self, source_code, *, accept_test_data):
                return {"source_code": source_code, "accepted": 0, "duplicate": 0, "rejected": 0}

        self.box(None).discover_now(self.code)   # switch off
        for driver in ("psycopg2", "psycopg"):
            with unittest.mock.patch.dict(os.environ, {"ANZMA_DRIVER": driver}):
                preview(self.code, accept_test_data=True)
        self.assertEqual(self.totals(), before)
        self.box(NoReplay(asset_sync(self.db))).discover_now(self.code)
        self.assertEqual(self.totals(), before)

        status = self.connector_status()
        self.assertIsNotNone(status[0][0])
        results, errors = [], []

        def replay():
            try:
                results.append(asset_sync(self.db).replay_unresolved(self.code, accept_test_data=True))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=replay) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        # 5 early events, 1 telemetry, 1 state, 1 old event stored; wrong unit, incompatible and too old refused
        self.assertEqual(sorted((r["accepted"], r["duplicate"], r["rejected"]) for r in results), [(0, 0, 0), (8, 0, 3)])

        after = self.totals()
        self.assertEqual({t: after[t] - before[t] for t in FACTS},
                         {"event_records": 6, "telemetry_records": 1, "equipment_state_records": 1})
        self.assertEqual((after["ingestion_batches"] - before["ingestion_batches"],
                          after["ingestion_rejections"] - before["ingestion_rejections"]), (1, 3))
        reasons = self.rows("""SELECT r.reason_code FROM ingestion_rejections r JOIN ingestion_batches b USING (ingestion_batch_id)
                               WHERE b.source_id = %s AND b.connector_name = 'anzma.core-replay' ORDER BY 1""", self.source_id)
        self.assertEqual([r["reason_code"] for r in reasons], ["EVENT_NOT_COMPATIBLE", "TIMESTAMP_TOO_OLD", "UNIT_MISMATCH"])
        stored = self.rows("SELECT received_at FROM event_records WHERE source_id = %s AND source_event_id = 'old-in-time'", self.source_id)
        self.assertEqual(stored[0]["received_at"], first_receipt)
        self.assertEqual(self.health_columns(), health)
        self.assertEqual(self.connector_status(), status)

        self.box(asset_sync(self.db)).discover_now(self.code)
        self.assertEqual(self.totals(), after)


if __name__ == "__main__":
    unittest.main()
