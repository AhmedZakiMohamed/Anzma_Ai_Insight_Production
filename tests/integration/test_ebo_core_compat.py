"""EBO -> Core -> analytics compatibility gate, on a disposable PostgreSQL.

Synthetic, EBO-SHAPED data only (no real ids or names). It drives the REAL ingestion box (`ingest_batch`, ingest 1.0) and
the REAL canonical analytics tools, and records what Core actually accepts, rejects and can use. Test-local helpers below
play the part of a connector mapper that does NOT exist in product code yet: the EBO connector today only discovers
inventory (manifest capability `discovery.assets`; no values, events or history are read).
"""
from __future__ import annotations

import hashlib
import secrets
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from app.boxes.db import api as db_api
from app.boxes.ingestion.api import asset_identity, ingestion_box
from app.boxes.ingestion.impl import inventory as inv
from app.boxes.analytics.impl.tools import devices_offline_frequency as dof
from app.boxes.analytics.impl.tools import doors_after_hours as dah
from app.boxes.analytics.impl.tools import maintenance_candidates as mc
from app.boxes.analytics.impl.tools.coverage import SourceCoverage

BUILDING = "MAIN-TOWER"
# EBO-shaped, synthetic. EBO ids are path-like strings (<=128 chars); names/units are EBO's own.
EBO_DOOR = "/Srv/Site/Level1/AccessDoor-01"
EBO_NET = "/Srv/Site/Level1/Switch-01"
EBO_HVAC = "/Srv/Site/Level1/AHU-01"
EBO_UNMAPPED = "/Srv/Site/Level9/Unlisted-Device"


class _Limiter:
    def retry_after(self, key):
        return None


class _Db:
    def connection(self, **_):
        return db_api.connect()


def z(ts: str) -> str:
    return ts


class EboCoreCompat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.tag = _Db(), secrets.token_hex(4)
        cls.box = ingestion_box(cls.db, _Limiter())
        cls.source_code = f"ebo-compat-{cls.tag}"
        prefix = secrets.token_hex(6)
        token = f"azk_{prefix}_{secrets.token_urlsafe(30)}"
        cls.auth = f"Bearer {token}"
        with cls.db.connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE buildings SET timezone='Africa/Cairo' WHERE building_code=%s", (BUILDING,))
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (BUILDING,))
            cls.building_id = cur.fetchone()["building_id"]
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           VALUES (%s,%s,'ebo-ews','0.1.0') RETURNING source_id""", (cls.source_code, cls.building_id))
            cls.source_id = cur.fetchone()["source_id"]
            cur.execute("""INSERT INTO source_credentials (source_id,key_prefix,key_hash,scopes) VALUES (%s,%s,%s,
                           ARRAY['ingest:telemetry','ingest:event','ingest:state','ingest:inventory'])""",
                        (cls.source_id, prefix, hashlib.sha256(token.encode()).hexdigest()))
            cls.assets = {}
            for key, system, ext in (("door", "ACCESS_CONTROL", EBO_DOOR), ("net", "NETWORKING", EBO_NET),
                                     ("hvac", "HVAC", EBO_HVAC)):
                code = f"ebo-{key}-{cls.tag}"
                cur.execute("""INSERT INTO assets (asset_code,name,asset_type,system_type_id,location_id)
                               SELECT %s,%s,%s,system_type_id,(SELECT location_id FROM locations WHERE building_id=%s
                               ORDER BY location_id LIMIT 1) FROM system_types WHERE code=%s RETURNING asset_id""",
                            (code, key, key, cls.building_id, system))
                cls.assets[key] = (code, cur.fetchone()["asset_id"])
            conn.commit()

    # ---- helpers --------------------------------------------------------------------------------------------------
    def map_ebo(self, ext, key):
        """The approved mapping step (scripts/ingestion_admin.py map-asset -> IdentityMappings.map_asset)."""
        with self.db.connection() as conn, conn.cursor() as cur:
            asset_identity(cur).map_asset(source_code=self.source_code, external_id=ext, asset_code=self.assets[key][0])
            conn.commit()

    def send(self, records, *, batch_id=None, mode="BACKFILL"):
        batch_id = batch_id or str(uuid.uuid4())
        body = {"contract_version": "1.0", "batch_id": batch_id,
                "sent_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source": {"source_code": self.source_code, "connector": {"name": "ebo-ews", "version": "0.1.0"}},
                "building_code": BUILDING, "delivery_mode": mode, "records": records}
        return self.box.ingest_batch(self.auth, body, batch_id=batch_id)

    def one(self, record):
        out = self.send([record])
        res = out.result["results"][0]
        return res["outcome"].lower(), res.get("reason_code")

    def rows(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def tool_cursor(self):
        conn = db_api.connect()
        conn.autocommit = True if hasattr(conn, "autocommit") else None
        cur = conn.cursor()
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        self.addCleanup(conn.close)
        return cur

    def event(self, ext, etype, ts, eid, **kw):
        return {"record_type": "event", "source_event_id": eid, "asset": {"external_id": ext}, "event_type": etype,
                "observed_at": ts, **kw}

    # ---- 1. identity: Core never auto-creates or auto-maps ---------------------------------------------------------
    def test_1_unmapped_ebo_id_is_rejected_and_listed_then_accepted_after_approved_mapping(self):
        rec = self.event(EBO_UNMAPPED, "heartbeat", "2026-12-05T10:00:00Z", f"hb-{self.tag}")
        status, code = self.one(rec)
        self.assertEqual((status, code), ("rejected", "ASSET_UNRESOLVED"))
        listed = self.rows("SELECT external_id FROM v_unmapped_external_assets WHERE source_id=%s", self.source_id) \
            if self.rows("SELECT 1 FROM information_schema.columns WHERE table_name='v_unmapped_external_assets' AND column_name='source_id'") \
            else self.rows("SELECT external_id FROM v_unmapped_external_assets WHERE source_code=%s", self.source_code)
        self.assertIn(EBO_UNMAPPED, [r["external_id"] for r in listed])
        self.assertEqual(self.rows("SELECT count(*) AS n FROM assets WHERE asset_code ILIKE %s", f"%{EBO_UNMAPPED}%")[0]["n"], 0)
        self.map_ebo(EBO_HVAC, "hvac")
        self.assertEqual(self.one(self.event(EBO_HVAC, "heartbeat", "2026-12-05T10:00:00Z", f"hb2-{self.tag}"))[0], "accepted")

    # ---- 2. telemetry contract: what an EBO point value must look like ---------------------------------------------
    def test_2_telemetry_rules_that_an_ebo_value_must_satisfy(self):
        self.map_ebo(EBO_HVAC, "hvac")
        def tel(**kw):
            base = {"record_type": "telemetry", "asset": {"external_id": EBO_HVAC}, "metric_code": "temperature",
                    "value": 21.5, "unit": "C", "observed_at": "2026-12-05T10:00:00Z"}
            return {**base, **kw}
        self.assertEqual(self.one(tel(observed_at="2026-12-05T10:01:00Z"))[0], "accepted")
        for kw, code in (({"unit": "°C"}, "UNIT_MISMATCH"),                       # EBO's own unit string is not canonical
                         ({"metric_code": "supply_air_temp"}, "UNKNOWN_METRIC"),   # an EBO point name is not a Core metric
                         ({"observed_at": "2026-12-05T12:00:00+02:00"}, "INVALID_TIMESTAMP"),
                         ({"value": "21.5"}, "INVALID_VALUE"), ({"value": True}, "INVALID_VALUE"),
                         ({"quality": "UNKNOWN"}, "SCHEMA_INVALID"),              # the SDK's TelemetryReading default quality
                         ({"metric_code": "packet_loss", "unit": "%"}, "METRIC_NOT_COMPATIBLE")):
            with self.subTest(code):
                self.assertEqual(self.one(tel(**kw)), ("rejected", code))
        # replay of the identical measurement is a duplicate; a different value for the same key is a CONFLICT (first wins)
        self.assertEqual(self.one(tel(observed_at="2026-12-05T10:01:00Z"))[0], "duplicate")
        self.assertEqual(self.one(tel(observed_at="2026-12-05T10:01:00Z", value=30.0)), ("rejected", "CONFLICT"))

    # ---- 3. after-hours doors: ingest -> persist -> canonical analytics ---------------------------------------------
    def test_3_door_events_flow_through_ingest_into_doors_after_hours(self):
        self.map_ebo(EBO_DOOR, "door")
        recs = [self.event(EBO_DOOR, "door_opened", "2026-12-03T19:00:00Z", f"d1-{self.tag}"),   # 21:00 Cairo: after hours
                self.event(EBO_DOOR, "door_opened", "2026-12-03T20:30:00Z", f"d2-{self.tag}"),   # 22:30 Cairo: after hours
                self.event(EBO_DOOR, "door_opened", "2026-12-03T09:00:00Z", f"d3-{self.tag}")]   # 11:00 Cairo: working hours
        bid = str(uuid.uuid4())
        first = self.send(recs, batch_id=bid)
        self.assertEqual(first.result["counts"]["accepted"], 3)
        self.assertTrue(self.send(recs, batch_id=bid).replay)                                      # idempotent batch replay
        again = self.send([recs[0]])                                                                # new batch, same source_event_id
        self.assertEqual(again.result["results"][0]["outcome"], "DUPLICATE")
        # without a trusted coverage attestation Core never calls the result complete
        plain = dah.run_doors_after_hours(self.tool_cursor(), building=BUILDING, start="2026-12-03", end="2026-12-03")
        self.assertEqual(sum(r["opening_count"] for r in plain.to_dict()["rows"] if r["asset_code"] == self.assets["door"][0]), 2)
        self.assertNotEqual(str(plain.status.value if hasattr(plain.status, "value") else plain.status).upper(), "COMPLETE")
        self.assertIn("COMPLETION_NOT_CONFIRMED", [l["code"] if isinstance(l, dict) else l.code.value
                                                    for l in plain.to_dict()["limitations"]])
        def attested(building, start, end, codes):
            return {c: SourceCoverage(c, True, True, start, end, end) for c in codes}
        full = dah.run_doors_after_hours(self.tool_cursor(), building=BUILDING, start="2026-12-03", end="2026-12-03",
                                         coverage_provider=attested)
        self.assertEqual(str(full.status.value if hasattr(full.status, "value") else full.status).upper(), "COMPLETE")

    # ---- 4. device offline frequency: which event types the analytics can actually use -----------------------------
    def test_4_offline_frequency_only_sees_catalogued_availability_pairs(self):
        self.map_ebo(EBO_NET, "net")
        n = self.tag
        # what a generic connector would naturally send: offline_start/offline_end. Core ACCEPTS them ...
        got = self.send([self.event(EBO_NET, "offline_start", "2026-12-04T08:00:00Z", f"os-{n}"),
                         self.event(EBO_NET, "offline_end", "2026-12-04T09:00:00Z", f"oe-{n}")])
        self.assertEqual(got.result["counts"]["accepted"], 2)
        def attested(building, start, end, codes):
            return {c: SourceCoverage(c, True, True, start, end, end) for c in codes}
        def sessions():
            env = dof.run_devices_offline_frequency(self.tool_cursor(), building=BUILDING, start="2026-12-04", end="2026-12-04",
                                                    coverage_provider=attested).to_dict()
            return sum(r.get("outages_started_in_period", 0) for r in env["rows"] if r.get("asset_code") == self.assets["net"][0])
        # ... but they are unclassified in the event catalogue (event_class NULL), so the analytics ignores them
        self.assertEqual(self.rows("SELECT event_class FROM event_types WHERE name='offline_start'")[0]["event_class"], None)
        self.assertEqual(sessions(), 0)
        # the catalogued availability pair (NETWORKING: link_down / link_up) is counted
        self.send([self.event(EBO_NET, "link_down", "2026-12-04T10:00:00Z", f"ld-{n}"),
                   self.event(EBO_NET, "link_up", "2026-12-04T10:30:00Z", f"lu-{n}")])
        self.assertEqual(sessions(), 1)

    # ---- 5. maintenance candidates: needs fault events + telemetry + attested history -------------------------------
    def test_5_maintenance_candidates_withholds_scores_without_attested_history(self):
        self.map_ebo(EBO_HVAC, "hvac")
        self.send([self.event(EBO_HVAC, "hvac_fault", "2026-12-04T05:00:00Z", f"hf-{self.tag}", severity="CRITICAL"),
                   self.event(EBO_HVAC, "hvac_recovered", "2026-12-04T06:00:00Z", f"hr-{self.tag}")])
        env = mc.run_maintenance_candidates(self.tool_cursor(), building=BUILDING, start="2026-12-04", end="2026-12-04").to_dict()
        self.assertEqual(env["status"], "PARTIAL")
        codes = {l["code"] for l in env["limitations"]}
        self.assertTrue({"POLICY_NOT_APPROVED", "COMPLETION_NOT_CONFIRMED"} <= codes)     # no approved policy, no attested history
        mine = [r for r in env["rows"] if r["asset_code"] == self.assets["hvac"][0]]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["fault_count"], 1)          # the ingested hvac_fault event IS seen ...
        self.assertIsNone(mine[0]["score"])                   # ... but no score is produced without attested history + policy
        # metric-based condition scoring needs telemetry; none was ingested for this asset, so there is no condition evidence
        self.assertIsNone(mine[0]["condition_value"])

    # ---- 6. inventory stays separate from operational data ---------------------------------------------------------
    def test_6_inventory_snapshot_writes_no_operational_or_mapping_rows(self):
        def counts():
            return [self.rows(f"SELECT count(*) AS n FROM {t} WHERE source_id=%s", self.source_id)[0]["n"] for t in
                    ("telemetry_records", "event_records", "equipment_state_records", "asset_external_ids", "ingestion_batches")]
        before = counts()
        assets = [{"external_id": "/Srv/Site/Level1/NewDevice", "asset_type": "device", "name": "n", "parent_external_id": None,
                   "location": None, "metadata": None}]
        points = [{"external_id": "/Srv/Site/Level1/NewDevice/Temp", "asset_external_id": "/Srv/Site/Level1/NewDevice",
                   "data_type": "float", "name": "Temp", "unit": "°C", "metadata": None}]
        b = {"contract_version": "inventory/1.1", "snapshot_id": f"s-{self.tag}", "source_code": self.source_code,
             "connector_id": "anzma.ebo-ews", "connector_version": "0.1.0", "generated_at": "2026-12-14T10:00:00Z",
             "complete": False, "blocking_issues": [{"kind": "unavailable_reference", "code": "subordinate_server_unavailable", "count": 68}],
             "assets": assets, "points": points, "evidence_origin": "lab_restored_backup", "scope": "local_server",
             "coverage": {"local": "incomplete", "site": "incomplete"}, "evidence_digest": None}
        b["content_hash"] = inv.content_hash(b)
        self.assertEqual(self.box.submit_inventory_snapshot(self.auth, b).result["authority"], "observed")
        self.assertEqual(counts(), before)
        # the inventory id is NOT mapped: sending an operational record for it is still ASSET_UNRESOLVED
        status, code = self.one(self.event("/Srv/Site/Level1/NewDevice", "heartbeat", "2026-12-06T10:00:00Z", f"x-{self.tag}"))
        self.assertEqual((status, code), ("rejected", "ASSET_UNRESOLVED"))

    # ---- 7. the T3 connector pipeline (mapping -> normalize -> batch) against the real ingestion box ----------------------
    def test_7_connector_pipeline_batches_are_accepted_and_unmapped_or_offline_never_arrive(self):
        from connectors.ebo_ews import mapping as sm
        from connectors.ebo_ews.batch import build_batches
        from connectors.ebo_ews.normalize import normalize_alarms, normalize_values
        from connectors.ebo_ews.readings import EwsAlarm, EwsReading
        with self.db.connection() as conn, conn.cursor() as cur:   # the connector's unit table must equal Core's seeded catalogue
            cur.execute("SELECT name, unit FROM metric_types")
            self.assertEqual({r["name"]: r["unit"] for r in cur.fetchall()}, dict(sm.METRIC_UNITS))
        self.map_ebo(EBO_HVAC, "hvac")
        doc = {"format": sm.FORMAT, "source_code": self.source_code, "building_code": BUILDING, "origin": "lab_restored_backup",
               "inventory_snapshot_ref": "sha256:" + "0" * 64,
               "points": [{"point_external_id": "01/Synth/AHU-01/SupplyTemp", "asset_external_id": EBO_HVAC, "metric_code": "temperature",
                           "source_unit": "degF", "conversion": "degF_to_C", "quality_rules": {"ok": "GOOD"}}],
               "alarm_sources": [{"alarm_source_id": "05/Synth/AHU-01/Fault", "asset_external_id": EBO_HVAC,
                                  "transition_map": {"raised": "hvac_fault", "cleared": "hvac_recovered"}, "severity_map": {"high": "CRITICAL"}}],
               "review": {"status": "draft"}}
        doc["review"] = {"status": "approved", "approved_by": sm.APPROVER, "approved_at": "2026-12-14T09:00:00Z", "approved_digest": sm.compute_digest(doc)}
        mapping = sm.parse_mapping(doc)
        t = datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc)
        retrieved = datetime(2026, 12, 10, 8, 5, 0, tzinfo=timezone.utc)
        values = normalize_values([EwsReading("01/Synth/AHU-01/SupplyTemp", 68.0, "ok", t),
                                   EwsReading("01/Synth/AHU-01/Unlisted", 1.0, "ok", t),            # not in the mapping: dropped
                                   EwsReading("01/Synth/AHU-01/SupplyTemp", 70.0, "ok", None)],     # no sample time: dropped, not sent
                                  mapping, retrieved_at=retrieved)
        alarms = normalize_alarms([EwsAlarm("05/Synth/AHU-01/Fault", "raised", t, alarm_id=f"occ-{self.tag}", priority="high"),
                                   EwsAlarm("05/Synth/AHU-01/Fault", "offline_start", t, priority="high")],   # unmapped transition: dropped
                                  mapping, retrieved_at=retrieved)
        self.assertEqual(values.dropped, {"unmapped": 1, "timestamp_unavailable": 1})
        self.assertEqual(alarms.dropped, {"transition_unmapped": 1})
        (batch,) = build_batches(values.records + alarms.records, mapping, delivery_mode="BACKFILL", sent_at=retrieved)
        out = self.box.ingest_batch(self.auth, batch, batch_id=batch["batch_id"])
        self.assertEqual(out.result["status"], "ACCEPTED", out.result)
        self.assertEqual([r["outcome"] for r in out.result["results"]], ["ACCEPTED", "ACCEPTED"])
        stored = self.rows("SELECT value, ts FROM telemetry_records WHERE source_id=%s AND ts=%s", self.source_id, t)
        self.assertEqual(len(stored), 1)
        self.assertAlmostEqual(float(stored[0]["value"]), 20.0, places=6)                          # 68 degF -> 20 C
        mine = self.rows("SELECT et.name FROM event_records er JOIN event_types et USING (event_type_id) "
                         "WHERE er.source_id=%s AND er.source_event_id=%s", self.source_id, f"occ-{self.tag}")
        self.assertEqual([r["name"] for r in mine], ["hvac_fault"])                                # the offline transition never reached Core
        # re-sending the same normalised records is idempotent (deterministic ids and timestamps)
        again = build_batches(values.records + alarms.records, mapping, delivery_mode="BACKFILL", sent_at=retrieved)[0]
        res = self.box.ingest_batch(self.auth, again, batch_id=again["batch_id"]).result["results"]
        self.assertTrue(all(r["outcome"] != "REJECTED" for r in res), res)

    def test_8_offline_pipeline_from_soap_shaped_responses_through_the_real_ingest_contract(self):
        """wire -> normalize -> approved mapping -> batch, then the REAL ingest box. Synthetic SOAP-shaped responses only."""
        from connectors.ebo_ews import mapping as sm
        from connectors.ebo_ews import pipeline as pl
        self.map_ebo(EBO_HVAC, "hvac")
        pt, alarm_src = "01/Synth/AHU-01/SupplyTemp", "05/Synth/AHU-01/Fault"
        doc = {"format": sm.FORMAT, "source_code": self.source_code, "building_code": BUILDING, "origin": "lab_restored_backup",
               "inventory_snapshot_ref": "sha256:" + "0" * 64,
               "points": [{"point_external_id": pt, "asset_external_id": EBO_HVAC, "metric_code": "temperature", "source_unit": "degF",
                           "conversion": "degF_to_C", "quality_rules": {"0": "GOOD"}}],      # arbitrary test token, not EBO's vocabulary
               "alarm_sources": [{"alarm_source_id": alarm_src, "asset_external_id": EBO_HVAC,
                                  "transition_map": {"1": "hvac_fault"}, "severity_map": {"2": "CRITICAL"}}],
               "review": {"status": "draft"}}
        doc["review"] = {"status": "approved", "approved_by": sm.APPROVER, "approved_at": "2026-12-14T09:00:00Z",
                         "approved_digest": sm.compute_digest(doc)}
        mapping = sm.parse_mapping(doc)
        t = datetime(2026, 12, 11, 8, 0, 0, tzinfo=timezone.utc)
        retrieved = datetime(2026, 12, 11, 8, 5, 0, tzinfo=timezone.utc)
        kw = dict(origin="lab_restored_backup", source_code=self.source_code, retrieved_at=retrieved, sent_at=retrieved)
        values = pl.process_values({"GetValuesItems": {"ValueItem": [
            {"Id": pt, "State": 0, "Value": "68", "TimeStamp": t},
            {"Id": pt, "State": 0, "Value": "70", "TimeStamp": None},                  # missing sample time: never sent
            {"Id": pt, "State": 5, "Value": "71", "TimeStamp": t},                     # unknown State: never sent
            {"Id": "01/Synth/AHU-01/Unlisted", "State": 0, "Value": "1", "TimeStamp": t}]}}, mapping, **kw)
        alarms = pl.process_alarms({"GetAlarmEventsAlarmEvents": {"AlarmEvent": [
            {"ID": f"pipe-{self.tag}", "SourceID": alarm_src, "TimeStampOccurrence": t, "TimeStampTransition": t, "Priority": 2, "State": 1},
            {"ID": f"pipe-off-{self.tag}", "SourceID": alarm_src, "TimeStampOccurrence": t, "TimeStampTransition": t, "Priority": 2, "State": 9}]}},
            mapping, policy=pl.AlarmTimePolicy("occurrence", sm.APPROVER), window_start=t - timedelta(hours=1),
            window_end=t + timedelta(hours=1), **kw)
        self.assertEqual(values.dropped, {"timestamp_unavailable": 1, "quality_unmapped": 1, "unmapped": 1})
        self.assertEqual(alarms.dropped, {"transition_unmapped": 1})
        for res in (values, alarms):
            (batch,) = res.batches
            out = self.box.ingest_batch(self.auth, batch, batch_id=batch["batch_id"])
            self.assertEqual(out.result["status"], "ACCEPTED", out.result)
            self.assertEqual([r["outcome"] for r in out.result["results"]], ["ACCEPTED"])
        rows = self.rows("SELECT value FROM telemetry_records WHERE source_id=%s AND ts=%s", self.source_id, t)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0]["value"]), 20.0, places=6)
        self.assertEqual(len(self.rows("SELECT 1 FROM event_records WHERE source_id=%s AND source_event_id=%s", self.source_id, f"pipe-{self.tag}")), 1)
        self.assertEqual(self.rows("SELECT 1 FROM event_records WHERE source_id=%s AND source_event_id=%s", self.source_id, f"pipe-off-{self.tag}"), [])
        # a re-run of the same responses is idempotent: nothing is rejected and no duplicate row appears
        again = pl.process_values({"GetValuesItems": {"ValueItem": [{"Id": pt, "State": 0, "Value": "68", "TimeStamp": t}]}}, mapping, **kw)
        res = self.box.ingest_batch(self.auth, again.batches[0], batch_id=again.batches[0]["batch_id"]).result["results"]
        self.assertTrue(all(r["outcome"] != "REJECTED" for r in res), res)
        self.assertEqual(len(self.rows("SELECT 1 FROM telemetry_records WHERE source_id=%s AND ts=%s", self.source_id, t)), 1)
        # source-origin separation: a different source's identity or a live declaration never passes the gate
        with self.assertRaises(sm.MappingError):
            pl.process_values({}, mapping, **{**kw, "origin": "live_customer_site"})
        with self.assertRaises(sm.MappingError):
            pl.process_values({}, mapping, **{**kw, "source_code": "some-live-source"})


    # ---- 8. canonical metric catalogue v2 (migration 031): Core validation of the HVAC / energy metrics ----------------
    def test_8_metric_catalogue_v2_core_validation_and_code_parity(self):
        from connectors.engine import units as cat
        self.map_ebo(EBO_HVAC, "hvac")
        self.map_ebo(EBO_NET, "net")
        # the DB catalogue is exactly the code catalogue: unit, description, dimension, kind, aggregation, range, system compat
        rows = {r["name"]: r for r in self.rows("""SELECT name, unit, description, dimension, measurement_kind, default_aggregation,
                                                   min_plausible, max_plausible FROM metric_types""")}
        self.assertEqual(set(rows), set(cat.METRIC_CATALOGUE))
        for code, d in cat.METRIC_CATALOGUE.items():
            r = rows[code]
            self.assertEqual((r["unit"], r["description"], r["dimension"], r["measurement_kind"], r["default_aggregation"],
                              r["min_plausible"], r["max_plausible"]),
                             (d.unit, d.description, d.dimension, d.kind, d.aggregation, d.min_plausible, d.max_plausible), code)
        compat = {(r["name"], r["code"]) for r in self.rows("""SELECT m.name, st.code FROM metric_type_system_compat c
                   JOIN metric_types m USING (metric_id) JOIN system_types st USING (system_type_id)""")}
        for d in cat.METRICS:
            for system in d.systems:
                self.assertIn((d.code, system), compat, d.code)

        n = [0]
        def tel(metric, value, unit=None, ext=EBO_HVAC, **kw):
            n[0] += 1
            return {"record_type": "telemetry", "asset": {"external_id": ext}, "metric_code": metric, "value": value,
                    "unit": unit or cat.METRIC_UNITS[metric], "observed_at": f"2026-12-07T10:{n[0]:02d}:00Z", **kw}
        good = {"energy_kwh": 1234.5, "chilled_water_flow": 85.2, "differential_pressure": 120.0, "valve_position": 45.0,
                "co2_concentration": 612.0}
        for metric, value in good.items():          # every new metric is accepted at its canonical unit and stored as GOOD
            self.assertEqual(self.one(tel(metric, value))[0], "accepted", metric)
        stored = {r["name"]: r for r in self.rows("""SELECT m.name, t.value, t.quality FROM telemetry_records t
                  JOIN metric_types m USING (metric_id) WHERE t.asset_id=%s AND m.name = ANY(%s)""",
                                                  self.assets["hvac"][1], list(good))}
        self.assertEqual({k: (v["value"], v["quality"]) for k, v in stored.items()}, {k: (v, "GOOD") for k, v in good.items()})
        # Core accepts ONLY the canonical unit: kW is not kWh, Wh/psi/L/s are connector source units, not Core units
        for metric, unit in (("energy_kwh", "kW"), ("energy_kwh", "Wh"), ("power_kw", "kWh"), ("chilled_water_flow", "m3"),
                             ("chilled_water_flow", "L/s"), ("differential_pressure", "psi"), ("differential_pressure", "bar"),
                             ("co2_concentration", "%"), ("valve_position", "ppm")):
            with self.subTest(metric=metric, unit=unit):
                self.assertEqual(self.one(tel(metric, 1.0, unit)), ("rejected", "UNIT_MISMATCH"))
        for metric in good:                          # not valid for another system (a network asset)
            with self.subTest(metric=metric):
                self.assertEqual(self.one(tel(metric, 1.0, ext=EBO_NET)), ("rejected", "METRIC_NOT_COMPATIBLE"))
        self.assertEqual(self.one(tel("energy_kwh", "1")), ("rejected", "INVALID_VALUE"))
        # out-of-range values are kept but marked BAD (never silently fixed or dropped); a cumulative counter is never negative
        for metric, value in (("energy_kwh", -1.0), ("co2_concentration", 20000.0), ("valve_position", 130.0),
                              ("differential_pressure", 9000.0), ("chilled_water_flow", 200000.0)):
            with self.subTest(metric=metric, value=value):
                rec = tel(metric, value)
                result = self.send([rec]).result
                self.assertEqual(result["results"][0]["outcome"].lower(), "accepted")
                self.assertTrue(any(w["code"] == "OUT_OF_PLAUSIBLE_RANGE" for w in result["warnings"]), result)
                self.assertEqual(self.rows("""SELECT t.quality FROM telemetry_records t JOIN metric_types m USING (metric_id)
                                              WHERE t.asset_id=%s AND m.name=%s AND t.value=%s""",
                                           self.assets["hvac"][1], metric, value)[0]["quality"], "BAD")
        # the original metrics keep NULL bounds: an extreme value is still stored as the connector sent it
        self.assertEqual(self.one(tel("temperature", 900.0))[0], "accepted")
        self.assertEqual(self.rows("""SELECT t.quality FROM telemetry_records t JOIN metric_types m USING (metric_id)
                                      WHERE t.asset_id=%s AND m.name='temperature' AND t.value=900""", self.assets["hvac"][1])[0]["quality"], "GOOD")


if __name__ == "__main__":
    unittest.main()
