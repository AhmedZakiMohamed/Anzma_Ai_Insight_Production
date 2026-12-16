"""T2 Core inventory on a disposable PostgreSQL (migration 025): the real box over the real tables.

Covers: complete / incomplete snapshots, scope-aware promotion, partial assets stored as observed, immutability
(UPDATE / DELETE refused), evidence origin separation, credential scope, and that assets / mappings are never touched."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import unittest

from app.boxes.db import api as db_api
from app.boxes.ingestion.api import IngestionError, ingestion_box
from app.boxes.ingestion.impl import inventory as inv

DIGEST = "sha256:" + "ab" * 32
SUB = ("unavailable_reference", "subordinate_server_unavailable", 68)
HIST = ("error_code", "INVALID_REFERENCE", 24)


def snapshot(source, *, snapshot_id, generated_at, complete=True, issues=(), origin="lab_restored_backup",
             scope="local_server", local=None, site="not_assessed", n_assets=3):
    assets = [{"external_id": f"A{i}", "asset_type": "device", "name": f"n{i}", "parent_external_id": None,
               "location": None, "metadata": None} for i in range(n_assets)]
    b = {"contract_version": "inventory/1.1", "snapshot_id": snapshot_id, "source_code": source,
         "connector_id": "vendor.conn", "connector_version": "1.0.0", "generated_at": generated_at, "complete": complete,
         "blocking_issues": [{"kind": k, "code": c, "count": n} for k, c, n in issues], "assets": assets,
         "points": [{"external_id": "P0", "asset_external_id": "A0", "data_type": "float", "name": None, "unit": None,
                     "metadata": {"k": 1}}] if n_assets else [],
         "evidence_origin": origin, "scope": scope,
         "coverage": {"local": local or ("complete" if complete else "incomplete"), "site": site},
         "evidence_digest": DIGEST if origin == "lab_restored_backup" else None}
    b["content_hash"] = inv.content_hash(b)
    return b


class _Limiter:
    def retry_after(self, key):
        return None


class _Db:
    def connection(self, **_):
        return db_api.connect()


class InventorySnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _Db()
        cls.box = ingestion_box(cls.db, _Limiter())
        cls.tag = secrets.token_hex(4)
        cls.source_code = f"inv-it-{cls.tag}"
        prefix = secrets.token_hex(6)
        cls.token = f"azk_{prefix}_{secrets.token_urlsafe(30)}"
        cls.auth = f"Bearer {cls.token}"
        digest = hashlib.sha256(cls.token.encode()).hexdigest()
        with cls.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings ORDER BY building_id LIMIT 1")
            building = cur.fetchone()["building_id"]
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           VALUES (%s,%s,'vendor.conn','1.0.0') RETURNING source_id""", (cls.source_code, building))
            cls.source_id = cur.fetchone()["source_id"]
            cur.execute("""INSERT INTO source_credentials (source_id, key_prefix, key_hash, scopes)
                           VALUES (%s,%s,%s,ARRAY['ingest:inventory'])""", (cls.source_id, prefix, digest))
            conn.commit()

    def count(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()["n"]

    def authority_pk(self, origin):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT snapshot_pk FROM inventory_authority WHERE source_id=%s AND evidence_origin=%s",
                        (self.source_id, origin))
            row = cur.fetchone()
            return row["snapshot_pk"] if row else None

    def submit(self, **kw):
        kw.setdefault("snapshot_id", f"s-{secrets.token_hex(4)}")
        return self.box.submit_inventory_snapshot(self.auth, snapshot(self.source_code, **kw))

    # ------------------------------------------------------------------ the tests
    def test_1_complete_local_snapshot_becomes_authoritative_for_local_scope_only(self):
        out = self.submit(snapshot_id="complete-1", generated_at="2026-12-14T10:00:00Z", origin="live_customer_site")
        self.assertEqual(out.result["authority"], "authoritative_local")
        self.assertEqual(out.result["coverage"], {"local": "complete", "site": "not_assessed"})
        self.assertIsNotNone(self.authority_pk("live_customer_site"))
        self.assertEqual(self.count("SELECT count(*) AS n FROM inventory_authority WHERE source_id=%s AND scope<>'local_server'",
                                    self.source_id), 0)

    def test_2_incomplete_snapshot_is_stored_as_observed_and_replaces_nothing(self):
        good = self.submit(snapshot_id="good-lab", generated_at="2026-12-14T10:00:00Z")
        pk_before = self.authority_pk("lab_restored_backup")
        bad = self.submit(snapshot_id="bad-lab", generated_at="2026-12-14T12:00:00Z", complete=False, issues=(SUB, HIST),
                          site="incomplete", n_assets=1)
        self.assertEqual(good.result["authority"], "authoritative_local")
        self.assertEqual((bad.result["authority"], bad.result["authority_reason"]), ("observed", "blocking_issues_present"))
        self.assertEqual(self.authority_pk("lab_restored_backup"), pk_before)
        self.assertEqual(self.count("""SELECT count(*) AS n FROM inventory_snapshot_assets a JOIN inventory_snapshots s USING (snapshot_pk)
                                       WHERE s.source_id=%s AND s.snapshot_id='bad-lab'""", self.source_id), 1)
        self.assertEqual(self.count("""SELECT count(*) AS n FROM inventory_snapshot_assets a JOIN inventory_snapshots s USING (snapshot_pk)
                                       WHERE s.source_id=%s AND s.snapshot_id='good-lab'""", self.source_id), 3)   # not shrunk

    def test_3_68_and_24_stay_separate_blocking_issues(self):
        out = self.submit(complete=False, issues=(SUB, HIST), site="incomplete", generated_at="2026-12-14T09:00:00Z")
        got = {(i["kind"], i["code"]): i["count"] for i in out.result["blocking_issues"]}
        self.assertEqual(got, {(SUB[0], SUB[1]): 68, (HIST[0], HIST[1]): 24})
        self.assertEqual(out.result["coverage"], {"local": "incomplete", "site": "incomplete"})

    def test_4_unavailable_subordinates_never_promote_even_when_local_is_claimed_complete(self):
        out = self.submit(complete=False, issues=(SUB,), local="complete", site="incomplete",
                          generated_at="2026-12-15T00:00:00Z", origin="live_customer_site")
        self.assertEqual(out.result["authority"], "observed")
        self.assertNotEqual(self.authority_pk("live_customer_site"),
                            self.count("SELECT snapshot_pk AS n FROM inventory_snapshots WHERE source_id=%s AND snapshot_id=%s",
                                       self.source_id, out.result["snapshot_id"]))

    def test_5_site_wide_snapshot_is_observed_and_the_schema_cannot_hold_a_site_pointer(self):
        out = self.submit(scope="site_wide", site="complete", generated_at="2026-12-14T08:00:00Z")
        self.assertEqual((out.result["authority"], out.result["authority_reason"]),
                         ("observed", "site_wide_promotion_not_approved"))
        with self.db.connection() as conn, conn.cursor() as cur:
            with self.assertRaises(Exception):
                cur.execute("""INSERT INTO inventory_authority (source_id, evidence_origin, scope, snapshot_pk)
                               SELECT source_id, evidence_origin, 'site_wide', snapshot_pk FROM inventory_snapshots
                               WHERE source_id=%s LIMIT 1""", (self.source_id,))
            conn.rollback()

    def test_6_snapshots_are_immutable(self):
        out = self.submit(generated_at="2026-12-14T07:00:00Z", complete=False, issues=(HIST,), site="incomplete")
        sid = out.result["snapshot_id"]
        for sql in ("UPDATE inventory_snapshots SET complete = false WHERE snapshot_id = %s",
                    "UPDATE inventory_snapshots SET evidence_origin = 'live_customer_site' WHERE snapshot_id = %s",
                    "DELETE FROM inventory_snapshots WHERE snapshot_id = %s",
                    "DELETE FROM inventory_snapshot_assets WHERE snapshot_pk = (SELECT snapshot_pk FROM inventory_snapshots WHERE snapshot_id = %s)",
                    "UPDATE inventory_snapshot_issues SET issue_count = 1 WHERE snapshot_pk = (SELECT snapshot_pk FROM inventory_snapshots WHERE snapshot_id = %s)"):
            with self.db.connection() as conn, conn.cursor() as cur:
                try:
                    cur.execute(sql, (sid,))
                    refused = False
                except Exception as exc:  # noqa: BLE001
                    refused = "append-only" in str(exc)
                conn.rollback()
                self.assertTrue(refused, sql)

    def test_7_database_checks_reject_inconsistent_rows(self):
        out = self.submit(complete=False, issues=(HIST,), site="incomplete", generated_at="2026-12-14T06:00:00Z")
        with self.db.connection() as conn, conn.cursor() as cur:
            with self.assertRaises(Exception):   # a snapshot with issues can never be recorded as authoritative
                cur.execute("""INSERT INTO inventory_snapshots (source_id, snapshot_id, contract_version, connector_id,
                    connector_version, generated_at, evidence_origin, scope, complete, local_coverage, site_coverage, content_hash,
                    asset_count, point_count, authority, authority_reason)
                    VALUES (%s,'forced','inventory/1.1','c','1.0.0',now(),'lab_restored_backup','local_server',false,'incomplete',
                    'incomplete','sha256:' || repeat('0',64),0,0,'authoritative_local','forced')""", (self.source_id,))
            conn.rollback()
        self.assertEqual(out.result["authority"], "observed")

    def test_8_lab_and_live_pointers_are_separate(self):
        self.submit(snapshot_id="sep-lab", generated_at="2026-12-20T10:00:00Z", origin="lab_restored_backup")
        self.submit(snapshot_id="sep-live", generated_at="2026-12-20T10:00:00Z", origin="live_customer_site")
        self.assertNotEqual(self.authority_pk("lab_restored_backup"), self.authority_pk("live_customer_site"))
        state = self.box.inventory_state(self.auth)["origins"]
        self.assertEqual(state["lab_restored_backup"]["authoritative_local_server"]["evidence_origin"], "lab_restored_backup")
        self.assertEqual(state["live_customer_site"]["authoritative_local_server"]["evidence_origin"], "live_customer_site")
        json.dumps(state, default=str)   # the state view is plain data

    def test_9_older_complete_snapshot_does_not_replace_a_newer_authoritative_one(self):
        self.submit(snapshot_id="new-1", generated_at="2026-12-30T10:00:00Z", origin="lab_restored_backup")
        old = self.submit(snapshot_id="old-1", generated_at="2026-12-29T10:00:00Z", origin="lab_restored_backup")
        self.assertEqual(old.result["authority_reason"], "not_newer_than_authoritative")
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("""SELECT s.snapshot_id FROM inventory_authority a JOIN inventory_snapshots s USING (snapshot_pk)
                           WHERE a.source_id=%s AND a.evidence_origin='lab_restored_backup'""", (self.source_id,))
            self.assertEqual(cur.fetchone()["snapshot_id"], "new-1")

    def test_10_replay_conflict_and_scope(self):
        first = self.submit(snapshot_id="rep-1", generated_at="2026-12-14T05:00:00Z")
        replay = self.box.submit_inventory_snapshot(
            self.auth, snapshot(self.source_code, snapshot_id="rep-1", generated_at="2026-12-14T05:00:00Z"))
        self.assertTrue(replay.replay)
        self.assertEqual(replay.result["content_hash"], first.result["content_hash"])
        with self.assertRaises(IngestionError) as e:
            self.box.submit_inventory_snapshot(self.auth, snapshot(
                self.source_code, snapshot_id="rep-1", generated_at="2026-12-14T05:00:00Z", origin="live_customer_site"))
        self.assertEqual(e.exception.status, 409)
        with self.db.connection() as conn, conn.cursor() as cur:   # a credential without the inventory scope is refused
            cur.execute("UPDATE source_credentials SET scopes=ARRAY['ingest:telemetry'] WHERE source_id=%s", (self.source_id,))
            conn.commit()
        try:
            with self.assertRaises(IngestionError) as denied:
                self.submit(generated_at="2026-12-14T04:00:00Z")
            self.assertEqual((denied.exception.status, denied.exception.code), (403, "SCOPE_DENIED"))
        finally:
            with self.db.connection() as conn, conn.cursor() as cur:
                cur.execute("UPDATE source_credentials SET scopes=ARRAY['ingest:inventory'] WHERE source_id=%s", (self.source_id,))
                conn.commit()

    def test_11_inventory_never_touches_assets_or_mappings(self):
        before = (self.count("SELECT count(*) AS n FROM assets"), self.count("SELECT count(*) AS n FROM asset_external_ids"),
                  self.count("SELECT count(*) AS n FROM connector_discovered_assets"))
        self.submit(generated_at="2026-12-14T03:00:00Z")
        self.submit(complete=False, issues=(SUB,), site="incomplete", generated_at="2026-12-14T03:30:00Z", n_assets=0)
        after = (self.count("SELECT count(*) AS n FROM assets"), self.count("SELECT count(*) AS n FROM asset_external_ids"),
                 self.count("SELECT count(*) AS n FROM connector_discovered_assets"))
        self.assertEqual(before, after)

    def test_12_credential_scope_check_accepts_inventory_and_rejects_unknown(self):
        with self.db.connection() as conn, conn.cursor() as cur:
            with self.assertRaises(Exception):
                cur.execute("UPDATE source_credentials SET scopes=ARRAY['ingest:everything'] WHERE source_id=%s", (self.source_id,))
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
