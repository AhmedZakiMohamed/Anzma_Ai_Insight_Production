"""Discovery box on a disposable PostgreSQL (migration 027): the real box over the real tables, on both installed drivers.

Covers: the migration (tables, schema_migrations row, re-apply is harmless); two and three runs with new / changed / missing /
returned and missing nodes carried; the gap_reasons TEXT[] round trip and its CHECK; a real rollback when an insert fails part-way;
the per-source advisory lock (same source serialises, another source is not blocked); run_discovery_from_inventory over a stored
inventory snapshot (points, unmapped points, incomplete snapshot). Every test makes its own source, so reruns stay clean (the
discovery tables, like the inventory tables, are append-only by convention and are not cleaned)."""
from __future__ import annotations

import hashlib
import secrets
import threading
import unittest
from pathlib import Path
from unittest import mock

import psycopg
import psycopg.errors
import psycopg2
import psycopg2.errors

from app.boxes.db import api as db_api
from app.boxes.discovery.api import DiscoveryError, RawNode, discovery_box
from app.boxes.discovery.types import GAP_REASONS
from app.boxes.ingestion.api import ingestion_box
from app.boxes.ingestion.impl import inventory as inv

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "027_discovery.sql"
DRIVERS = ("psycopg2", "psycopg")
CHECK_VIOLATIONS = (psycopg2.errors.CheckViolation, psycopg.errors.CheckViolation)


class _Limiter:
    def retry_after(self, key):
        return None


class _Db:
    def __init__(self, driver=""):
        self.driver = driver

    def connection(self, **_):
        return db_api.connect(driver=self.driver) if self.driver else db_api.connect()


def n(ext, parent=None, *, points=1, name=None, complete=True):
    return RawNode(ext, parent, "folder", name or f"name-{ext}", f"/{ext}", points, complete)


class DiscoveryStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.tag = _Db(), secrets.token_hex(4)
        cls.box = discovery_box(cls.db)
        cls.ingest = ingestion_box(cls.db, _Limiter())
        cls.count_n = 0
        with cls.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings ORDER BY building_id LIMIT 1")
            cls.building = cur.fetchone()["building_id"]
            cur.execute("""SELECT a.asset_id FROM assets a JOIN locations l USING (location_id) WHERE l.building_id=%s
                           ORDER BY a.asset_id LIMIT 1""", (cls.building,))
            cls.asset = cur.fetchone()["asset_id"]
            conn.commit()

    # ------------------------------------------------------------------ helpers
    def new_source(self, credentials=False):
        """A fresh data source (and, for the inventory path, a key with the inventory scope)."""
        DiscoveryStoreTests.count_n += 1
        code = f"disc-it-{self.tag}-{self.count_n}"
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           VALUES (%s,%s,'vendor.conn','1.0.0') RETURNING source_id""", (code, self.building))
            sid, auth = cur.fetchone()["source_id"], None
            if credentials:
                prefix = secrets.token_hex(6)
                token = f"azk_{prefix}_{secrets.token_urlsafe(30)}"
                cur.execute("""INSERT INTO source_credentials (source_id, key_prefix, key_hash, scopes)
                               VALUES (%s,%s,%s,ARRAY['ingest:inventory'])""", (sid, prefix, hashlib.sha256(token.encode()).hexdigest()))
                auth = f"Bearer {token}"
            conn.commit()
        return sid, code, auth

    def one(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    # ------------------------------------------------------------------ 1. migration
    def test_1_migration_is_applied_and_reapplying_it_is_harmless(self):
        sid, code, _ = self.new_source()
        run = self.box.run_discovery_from_nodes(code, [n("a")])
        tables = ("discovery_runs", "discovery_raw_nodes", "discovery_tree_nodes", "discovery_audit")
        for t in tables:
            self.assertTrue(self.one("SELECT to_regclass(%s) IS NOT NULL AS ok", f"public.{t}")["ok"], t)
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='027_discovery'")["n"], 1)
        conn = self.db.connection()
        try:
            conn.autocommit = True      # the file has its own BEGIN / COMMIT
            with conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
        finally:
            conn.close()
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='027_discovery'")["n"], 1)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_runs WHERE run_id=%s", run.run_id)["n"], 1)   # data kept
        self.assertEqual(self.box.health()["status"], "ok")
        # the audit line is stored: counts only
        audit = self.one("SELECT actor, message, counts FROM discovery_audit WHERE run_id=%s", run.run_id)
        self.assertEqual((audit["actor"], audit["message"]), ("discovery", "auto-approved by discovery"))
        self.assertEqual(audit["counts"]["nodes"], 1)
        self.assertNotIn("name-a", str(audit["counts"]))

    # ------------------------------------------------------------------ 2. runs and diff
    def test_2_runs_diff_missing_carried_and_returned(self):
        _, code, _ = self.new_source()
        first = self.box.run_discovery_from_nodes(code, [n("a"), n("b", "a"), n("c", "a")])
        self.assertEqual((first.node_count, first.new_count, first.missing_count), (3, 3, 0))
        second = self.box.run_discovery_from_nodes(code, [n("a"), n("b", "a", name="renamed"), n("d", "a")])
        self.assertEqual((second.new_count, second.changed_count, second.missing_count, second.returned_count), (1, 1, 1, 0))
        diff = self.box.diff_runs(code, first.run_id, second.run_id)
        self.assertEqual((diff.new, diff.changed, diff.missing, diff.returned), (("d",), ("b",), ("c",), ()))
        self.assertEqual(self.box.diff_runs(code), diff)                     # default = the two newest runs
        status = {x.external_id: x.status for x in self.box.latest_tree(code).nodes}
        self.assertEqual(status, {"a": "active", "b": "active", "c": "missing", "d": "active"})   # c carried, not deleted
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_raw_nodes WHERE run_id=%s", second.run_id)["n"], 3)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_tree_nodes WHERE run_id=%s", second.run_id)["n"], 4)
        third = self.box.run_discovery_from_nodes(code, [n("a"), n("b", "a", name="renamed"), n("c", "a"), n("d", "a")])
        self.assertEqual((third.new_count, third.returned_count, third.missing_count), (0, 1, 0))
        back = self.box.diff_runs(code)
        self.assertEqual((back.new, back.returned, back.missing), ((), ("c",), ()))
        with self.assertRaises(DiscoveryError) as other:
            self.box.diff_runs(self._other_source_run_code(), first.run_id, second.run_id)    # another source's runs: not reachable
        self.assertEqual(other.exception.code, "RUN_NOT_FOUND")

    def _other_source_run_code(self):
        _, code, _ = self.new_source()
        self.box.run_discovery_from_nodes(code, [n("z")])
        return code

    # ------------------------------------------------------------------ 3. gap_reasons array, on each driver
    def test_3_gap_reasons_round_trip_on_each_driver_and_the_check_rejects_unknown(self):
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                _, code, _ = self.new_source()
                box = discovery_box(_Db(driver))
                run = box.run_discovery_from_nodes(code, [n("ok"), n("o", "gone", points=0), n("p", complete=False, points=0)])
                tree = {x.external_id: x for x in box.latest_tree(code).nodes}
                self.assertEqual(tree["o"].gap_reasons, ("orphan_parent_missing", "no_data"))   # GAP_REASONS order
                self.assertEqual(tree["p"].gap_reasons, ("discovery_incomplete",))
                self.assertEqual(tree["ok"].gap_reasons, ())                                   # empty array round-trips
                self.assertEqual([(g.external_id, g.reason) for g in box.gaps(code)],
                                 [("o", "orphan_parent_missing"), ("o", "no_data"), ("p", "discovery_incomplete")])
                self.assertEqual(run.gap_count, 3)
                raw = self.one("SELECT gap_reasons FROM discovery_tree_nodes WHERE run_id=%s AND external_id='o'", run.run_id)
                self.assertEqual(list(raw["gap_reasons"]), ["orphan_parent_missing", "no_data"])
                conn = _Db(driver).connection()                     # all five reasons bound as one list parameter on this driver
                try:
                    with conn.cursor() as cur:
                        cur.execute("""INSERT INTO discovery_tree_nodes (run_id, external_id, kind, confidence, status, gap_reasons,
                                       vendor_type, point_count) VALUES (%s,'all5','unclassified',0,'active',%s::text[],'folder',0)
                                       RETURNING gap_reasons""", (run.run_id, list(GAP_REASONS)))
                        self.assertEqual(list(cur.fetchone()["gap_reasons"]), list(GAP_REASONS))
                finally:
                    conn.rollback()
                    conn.close()
        run_id = self.one("SELECT max(run_id) AS r FROM discovery_runs")["r"]
        for bad in ("ARRAY['bogus']::text[]", "ARRAY['no_data','bogus']::text[]"):
            conn = self.db.connection()
            try:
                with self.assertRaises(CHECK_VIOLATIONS):
                    with conn.cursor() as cur:
                        cur.execute(f"""INSERT INTO discovery_tree_nodes (run_id, external_id, kind, confidence, status, gap_reasons,
                                        vendor_type, point_count) VALUES (%s,'bad','unclassified',0,'active',{bad},'folder',0)""",
                                    (run_id,))
            finally:
                conn.rollback()
                conn.close()

    def test_3b_both_drivers_are_installed_and_selectable(self):
        for driver in DRIVERS:
            conn = _Db(driver).connection()
            try:
                self.assertTrue(type(conn).__module__.startswith(driver), (driver, type(conn).__module__))
            finally:
                conn.close()

    # ------------------------------------------------------------------ 4. real rollback
    def test_4_a_failure_part_way_leaves_no_run_and_no_nodes(self):
        sid, code, _ = self.new_source()
        ids = [f"rb-{self.tag}-{i}" for i in range(3)]
        nodes = [n(i) for i in ids]

        def count_all():
            return (self.one("SELECT count(*) AS n FROM discovery_runs WHERE source_id=%s", sid)["n"],
                    self.one("SELECT count(*) AS n FROM discovery_raw_nodes WHERE external_id = ANY(%s)", ids)["n"],
                    self.one("SELECT count(*) AS n FROM discovery_tree_nodes WHERE external_id = ANY(%s)", ids)["n"])

        def audit_fk_violation(cur, run_id, entry):
            cur.execute("INSERT INTO discovery_audit (run_id, actor, action, message, counts) VALUES (-1,'x','y','z','{}'::jsonb)")

        with mock.patch.object(db_api, "insert_discovery_audit", audit_fk_violation):       # run, raw and tree rows are already inserted
            with self.assertRaises(Exception) as err:
                self.box.run_discovery_from_nodes(code, nodes)
        self.assertNotIsInstance(err.exception, DiscoveryError)
        self.assertEqual(count_all(), (0, 0, 0))
        real_nodes = db_api.insert_discovery_nodes

        def nodes_then_crash(cur, run_id, raw, tree):
            real_nodes(cur, run_id, raw, tree)
            raise RuntimeError("crash after the nodes were written")

        with mock.patch.object(db_api, "insert_discovery_nodes", nodes_then_crash):
            with self.assertRaises(RuntimeError):
                self.box.run_discovery_from_nodes(code, nodes)
        self.assertEqual(count_all(), (0, 0, 0))
        ok = self.box.run_discovery_from_nodes(code, nodes)                                  # nothing is stuck: a clean run works
        self.assertEqual((ok.new_count, count_all()), (3, (1, 3, 3)))

    # ------------------------------------------------------------------ 5. per-source advisory lock
    def test_5_runs_of_one_source_serialise_and_other_sources_are_not_blocked(self):
        sid, code, _ = self.new_source()
        _, other_code, _ = self.new_source()
        holder = self.db.connection()
        try:
            cur = holder.cursor()
            db_api.lock_discovery_source(cur, sid)                  # an open run of this source holds the lock
            done = threading.Event()
            result = {}

            def blocked_run():
                result["run"] = self.box.run_discovery_from_nodes(code, [n("x")])
                done.set()
            worker = threading.Thread(target=blocked_run)
            worker.start()
            self.assertFalse(done.wait(2.0), "the second run of the same source must wait for the lock")
            self.assertEqual(self.box.run_discovery_from_nodes(other_code, [n("x")]).new_count, 1)   # another source is free
            holder.commit()                                         # releases the transaction lock
        finally:
            holder.close()
        worker.join(30)
        self.assertTrue(done.is_set() and result["run"].new_count == 1)

    def test_5b_two_simultaneous_runs_still_compare_with_the_run_before_them(self):
        _, code, _ = self.new_source()
        runs, gate = [], threading.Barrier(2)

        def go():
            gate.wait(10)
            runs.append(self.box.run_discovery_from_nodes(code, [n("a"), n("b", "a")]))
        threads = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        first, second = sorted(runs, key=lambda r: r.run_id)
        self.assertEqual((first.new_count, second.new_count, second.changed_count), (2, 0, 0))   # without the lock both would say 2 new

    # ------------------------------------------------------------------ 6. from a stored inventory snapshot
    def snapshot(self, code, snapshot_id, generated_at, *, complete=True):
        assets = [{"external_id": "R", "asset_type": "folder", "name": "Root", "parent_external_id": None, "location": "/R", "metadata": None},
                  {"external_id": "D1", "asset_type": "device", "name": "D1", "parent_external_id": "R", "location": "/R/D1", "metadata": None},
                  {"external_id": "D2", "asset_type": "device", "name": "D2", "parent_external_id": "R", "location": "/R/D2", "metadata": None},
                  {"external_id": "D3", "asset_type": "device", "name": "D3", "parent_external_id": "R", "location": "/R/D3", "metadata": None}]
        points = [{"external_id": f"P{i}", "asset_external_id": dev, "data_type": "float", "name": None, "unit": None, "metadata": None}
                  for i, dev in enumerate(["D1", "D1", "D2", "D2", "D2"])]
        b = {"contract_version": "inventory/1.1", "snapshot_id": snapshot_id, "source_code": code, "connector_id": "vendor.conn",
             "connector_version": "1.0.0", "generated_at": generated_at, "complete": complete,
             "blocking_issues": [] if complete else [{"kind": "error_code", "code": "INVALID_REFERENCE", "count": 1}],
             "assets": assets, "points": points, "evidence_origin": "live_customer_site", "scope": "local_server",
             "coverage": {"local": "complete" if complete else "incomplete", "site": "not_assessed" if complete else "incomplete"},
             "evidence_digest": None}
        b["content_hash"] = inv.content_hash(b)
        return b

    def test_6_inventory_path_reads_the_stored_snapshot_points_and_mapping(self):
        sid, code, auth = self.new_source(credentials=True)
        with self.assertRaises(DiscoveryError) as none:
            self.box.run_discovery_from_inventory(code)
        self.assertEqual(none.exception.code, "NO_INVENTORY")
        self.ingest.submit_inventory_snapshot(auth, self.snapshot(code, f"s1-{self.tag}", "2026-12-14T10:00:00Z"))
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO asset_external_ids (source_id, external_id, asset_id) VALUES (%s,'D1',%s)", (sid, self.asset))
            conn.commit()                                                                    # D1 is mapped; D2 and D3 are not
        run = self.box.run_discovery_from_inventory(code)
        self.assertEqual((run.node_count, run.complete), (4, True))
        tree = {x.external_id: x for x in self.box.latest_tree(code).nodes}
        self.assertEqual({k: v.point_count for k, v in tree.items()}, {"R": 0, "D1": 2, "D2": 3, "D3": 0})
        self.assertEqual({k: v.gap_reasons for k, v in tree.items()},
                         {"R": ("no_data",), "D1": (), "D2": ("unmapped_points",), "D3": ("no_data",)})
        self.assertEqual((tree["D1"].parent_external_id, tree["D1"].vendor_type, tree["D1"].path), ("R", "device", "/R/D1"))
        # a newer, incomplete snapshot: nothing it lists is trusted
        self.ingest.submit_inventory_snapshot(auth, self.snapshot(code, f"s2-{self.tag}", "2026-12-14T11:00:00Z", complete=False))
        partial = self.box.run_discovery_from_inventory(code)
        self.assertFalse(partial.complete)
        reasons = {x.external_id: x.gap_reasons for x in self.box.latest_tree(code).nodes}
        self.assertTrue(all("discovery_incomplete" in r for r in reasons.values()))
        self.assertNotIn("no_data", reasons["R"])                                            # an incomplete listing never claims no data
        self.assertIn("unmapped_points", reasons["D2"])


if __name__ == "__main__":
    unittest.main()
