from datetime import datetime, timedelta, timezone
from uuid import uuid4
import psycopg
from tests.integration import test_identity_mappings_sql as base
from app.boxes.ingestion.api import IdentityMappings, MapRequest
from app.boxes.ingestion.impl.batches import process_batch
from app.boxes.ingestion.impl.identity_pg import IdentityPostgresStore

Z = "%Y-%m-%dT%H:%M:%SZ"
VIOLATION = psycopg.errors.IntegrityConstraintViolation


class IdentityLockTests(base.IdentityMappingsPostgresTests):
    def _ingest(self, source_code, building_code, records):
        row = self.conn.execute("SELECT source_id,source_code,building_id,max_backdate_days FROM data_sources "
                                "WHERE source_code=%s", (source_code,)).fetchone()
        source = {**row, "scopes": ["ingest:telemetry", "ingest:event", "ingest:state"]}
        now = datetime.now(timezone.utc)
        body = {"batch_id": str(uuid4()), "contract_version": "1.0", "sent_at": now.strftime(Z),
                "building_code": building_code,
                "source": {"source_code": source_code, "connector": {"name": "t", "version": "1"}},
                "records": records}
        with self.conn.cursor() as cur:
            return process_batch(cur, source, body, now)[0]

    def _state(self, asset):
        return {"record_type": "state", "asset": asset, "reported_state": "RUNNING",
                "observed_at": (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(Z)}

    # ---- A) immutability
    def test_asset_external_ids_append_only(self):
        self.identities.map_asset(source_code=self.source_code, external_id="E1", asset_code=self.door_a)  # INSERT ok
        with self.assertRaises(VIOLATION):
            self.conn.execute("UPDATE asset_external_ids SET external_id='E2' WHERE external_id='E1'")
        with self.assertRaises(VIOLATION):
            self.conn.execute("DELETE FROM asset_external_ids WHERE external_id='E1'")

    def test_building_code_rules(self):
        self.conn.execute("ALTER TABLE buildings ALTER COLUMN building_code DROP NOT NULL")
        b = self.conn.execute("INSERT INTO buildings(name,building_code) VALUES ('Lock Test',NULL) "
                              "RETURNING building_id").fetchone()["building_id"]
        self.conn.execute("UPDATE buildings SET building_code='LOCK-1' WHERE building_id=%s", (b,))   # NULL -> value
        self.conn.execute("UPDATE buildings SET name='Renamed' WHERE building_id=%s", (b,))           # unrelated
        with self.assertRaises(VIOLATION):
            self.conn.execute("UPDATE buildings SET building_code='LOCK-2' WHERE building_id=%s", (b,))
        with self.assertRaises(VIOLATION):
            self.conn.execute("UPDATE buildings SET building_code=NULL WHERE building_id=%s", (b,))

    def test_data_source_identity_locked_but_backdate_editable(self):
        self.conn.execute("UPDATE data_sources SET max_backdate_days=30 WHERE source_id=%s", (self.source_id,))
        self.conn.execute("UPDATE data_sources SET last_error='x' WHERE source_id=%s", (self.source_id,))
        with self.assertRaises(VIOLATION):
            self.conn.execute("UPDATE data_sources SET source_code='NEW' WHERE source_id=%s", (self.source_id,))
        with self.assertRaises(VIOLATION):
            self.conn.execute("UPDATE data_sources SET building_id=%s WHERE source_id=%s",
                              (self.building_b, self.source_id))

    # ---- B/D/E) scoped identity, aliases, persistence
    def test_scoping_aliases_and_persistence(self):
        src_b_bld = self._create_source(f"IDENTITY-C-{uuid4().hex[:6]}", self.building_b)
        src_b_code = self.conn.execute("SELECT source_code FROM data_sources WHERE source_id=%s",
                                       (src_b_bld,)).fetchone()["source_code"]
        self.identities.map_asset(source_code=self.source_code, external_id="SHARED", asset_code=self.door_a)
        self.identities.map_asset(source_code=self.source_b_code, external_id="SHARED", asset_code=self.door_b)
        self.identities.map_asset(source_code=self.source_code, external_id="ALIAS-2", asset_code=self.door_a)
        self.identities.map_asset(source_code=src_b_code, external_id="SHARED", asset_code=self.other_building_asset)
        r = lambda s, e: self.identities.resolve_asset(source_code=s, external_id=e).asset_code
        self.assertEqual(r(self.source_code, "SHARED"), self.door_a)
        self.assertEqual(r(self.source_b_code, "SHARED"), self.door_b)
        self.assertEqual(r(src_b_code, "SHARED"), self.other_building_asset)
        self.assertEqual(r(self.source_code, "ALIAS-2"), self.door_a)   # multiple aliases -> same asset

        # mapped only under another source -> ASSET_UNRESOLVED (not ASSET_NOT_PERMITTED), no leakage
        self.identities.map_asset(source_code=self.source_b_code, external_id="ONLY-B", asset_code=self.door_b)
        out = self._ingest(self.source_code, "MAIN-TOWER", [self._state({"external_id": "ONLY-B"})])
        self.assertEqual(out["results"][0]["reason_code"], "ASSET_UNRESOLVED")
        n = self.conn.execute("SELECT count FROM v_unmapped_external_assets WHERE source=%s AND external_id='ONLY-B'",
                              (self.source_code,)).fetchone()["count"]
        self.assertEqual(n, 1)

        # persistence: state and event rows carry the exact external_id used
        ok = self._ingest(self.source_code, "MAIN-TOWER", [self._state({"external_id": "ALIAS-2"})])
        self.assertEqual(ok["results"][0]["outcome"], "ACCEPTED")
        row = self.conn.execute("SELECT external_id FROM equipment_state_records WHERE source_id=%s",
                                (self.source_id,)).fetchone()
        self.assertEqual(row["external_id"], "ALIAS-2")
        # TODO same for an event: record_type=event, event_type='door_opened', source_event_id='e1', then assert
        # event_records.external_id; and an asset_code payload must leave external_id NULL.

    # ---- C) contract
    def test_numeric_asset_id_rejected_and_asset_code_still_works(self):
        out = self._ingest(self.source_code, "MAIN-TOWER", [self._state({"asset_id": 5})])
        self.assertEqual(out["results"][0]["reason_code"], "SCHEMA_INVALID")
        out = self._ingest(self.source_code, "MAIN-TOWER", [self._state({"asset_code": self.door_a, "external_id": "x"})])
        self.assertEqual(out["results"][0]["reason_code"], "SCHEMA_INVALID")
        out = self._ingest(self.source_code, "MAIN-TOWER", [self._state({"asset_code": self.door_a})])
        self.assertEqual(out["results"][0]["outcome"], "ACCEPTED")

    # ---- F) map_many (needs a real transaction -> autocommit off)
    def test_map_many(self):
        self.conn.autocommit = False
        ids = IdentityMappings(IdentityPostgresStore(self.conn.cursor()))
        good = [MapRequest(self.source_code, "M1", self.door_a), MapRequest(self.source_code, "M2", self.door_b)]
        count = lambda: self.conn.execute("SELECT count(*) AS n FROM asset_external_ids WHERE external_id LIKE 'M%%'"
                                          ).fetchone()["n"]
        self.assertTrue(ids.map_many(good).ok)                      # default dry_run=True
        self.assertEqual(count(), 0)
        bad = good + [MapRequest(self.source_code, "M1", self.door_b)]  # same id, different asset
        res = ids.map_many(bad, dry_run=False)
        self.assertFalse(res.ok); self.assertEqual(res.items[2].status, "CONFLICT"); self.assertEqual(count(), 0)
        dup = good + [MapRequest(self.source_code, "M1", self.door_a)]
        res = ids.map_many(dup, dry_run=False)
        self.assertTrue(res.applied); self.assertEqual(res.items[2].status, "DUPLICATE_INPUT")
        self.conn.commit(); self.assertEqual(count(), 2)