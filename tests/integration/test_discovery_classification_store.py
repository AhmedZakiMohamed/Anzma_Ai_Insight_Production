"""Discovery classification on a disposable PostgreSQL (migration 029): the real SQL of discovery_class_rows over the real tables, on both
installed drivers, plus the Discovery box over the real store.

Covers: the migration re-apply; the round trip of class runs and proposals (all kinds and states, safety, candidates JSONB, metric_suggestions
TEXT[]); the table CHECKs; the FOR UPDATE lock and the conditional UPDATE of a decision (a second decision gets 409); the carry-over of decisions
between classification runs; retention (newest 20 class runs per source, nothing else deleted); the audit rows; the building-scoped, capped
asset read; and that no Core row is written. Every test makes its own source, so reruns stay clean (the discovery tables are append-only by
convention and are not cleaned, like test_discovery_store.py)."""
from __future__ import annotations

import secrets
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import psycopg
import psycopg.errors
import psycopg2
import psycopg2.errors

from app.boxes.db import api as db_api
from app.boxes.db.impl import discovery_class_rows
from app.boxes.discovery.api import DiscoveryError, RawNode, discovery_box

MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "029_discovery_classification.sql"
DRIVERS = ("psycopg2", "psycopg")
CHECK_VIOLATIONS = (psycopg2.errors.CheckViolation, psycopg.errors.CheckViolation)
KINDS = ("building", "floor", "zone", "equipment", "point", "source", "folder", "unknown")
BIG_USER = 5_000_000_000          # does not fit an INTEGER: proves decided_by is a BIGINT
DECIDED_AT = datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc)


class _Db:
    def __init__(self, driver=""):
        self.driver = driver

    def connection(self, **_):
        return db_api.connect(driver=self.driver) if self.driver else db_api.connect()


def node(ext, parent=None, name=None, vtype="weird"):
    """A leaf nothing matches: kind unknown, confidence 0, needs review (with a child it becomes a folder at 0.60: still review)."""
    return RawNode(ext, parent, vtype, name or f"zq{ext}", f"/{ext}", 1, True)


def row(ext, kind="unknown", state="needs_review", **kw):
    base = {"external_id": ext, "kind": kind, "confidence": 0.5, "reason": "test rule", "state": state, "safety": False,
            "asset_candidates": [], "metric_suggestions": [], "decided_by": None, "decided_at": None}
    return {**base, **kw}


class DiscoveryClassificationStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db, cls.tag, cls.count_n = _Db(), secrets.token_hex(4), 0
        cls.box = discovery_box(cls.db)
        with cls.db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings ORDER BY building_id")
            buildings = [r["building_id"] for r in cur.fetchall()]
            cls.building, cls.other_building = buildings[0], (buildings[1] if len(buildings) > 1 else None)
            cur.execute("""SELECT a.asset_id, a.asset_code, a.name FROM assets a JOIN locations l USING (location_id) WHERE l.building_id=%s
                           AND length(btrim(a.name)) > 0 ORDER BY a.asset_id""", (cls.building,))
            cls.assets = [dict(r) for r in cur.fetchall()]
            conn.commit()

    # ------------------------------------------------------------------ helpers
    def new_source(self):
        DiscoveryClassificationStoreTests.count_n += 1
        code = f"cls-it-{self.tag}-{self.count_n}"
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO data_sources (source_code, building_id, connector_name, connector_version)
                           VALUES (%s,%s,'vendor.conn','1.0.0') RETURNING source_id""", (code, self.building))
            sid = cur.fetchone()["source_id"]
            conn.commit()
        return sid, code

    def one(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def classified(self, nodes):
        """A fresh source with one discovery run of ``nodes``, classified once. (source_id, code, discovery run id, ClassificationRun)."""
        sid, code = self.new_source()
        run = self.box.run_discovery_from_nodes(code, nodes)
        return sid, code, run.run_id, self.box.classify_latest(code)

    def by_id(self, code):
        return {p.external_id: p for p in self.box.proposals(code)}

    def core_snapshot(self, sid):
        """Core rows of this source's building and the source row itself: must not change by classification or a decision."""
        return (self.one("SELECT count(*) AS n FROM assets a JOIN locations l USING (location_id) WHERE l.building_id=%s", self.building)["n"],
                self.one("SELECT count(*) AS n FROM locations WHERE building_id=%s", self.building)["n"],
                self.one("SELECT count(*) AS n FROM asset_external_ids WHERE source_id=%s", sid)["n"],
                self.one("SELECT to_jsonb(d)::text AS j FROM data_sources d WHERE source_id=%s", sid)["j"])

    # ------------------------------------------------------------------ 1. migration
    def test_1_migration_is_applied_and_reapplying_it_is_harmless(self):
        _, code, _, made = self.classified([node("a")])
        for t in ("discovery_class_runs", "discovery_proposals"):
            self.assertTrue(self.one("SELECT to_regclass(%s) IS NOT NULL AS ok", f"public.{t}")["ok"], t)
        version = "SELECT count(*) AS n FROM schema_migrations WHERE version='029_discovery_classification'"
        self.assertEqual(self.one(version)["n"], 1)
        conn = self.db.connection()
        try:
            conn.autocommit = True      # the file has its own BEGIN / COMMIT
            with conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
        finally:
            conn.close()
        self.assertEqual(self.one(version)["n"], 1)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_class_runs WHERE class_run_id=%s", made.class_run_id)["n"], 1)   # data kept
        self.assertEqual(len(self.box.proposals(code)), 1)

    # ------------------------------------------------------------------ 2. round trip on each driver
    def test_2_class_run_and_proposals_round_trip_on_each_driver(self):
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                sid, code = self.new_source()
                run = self.box.run_discovery_from_nodes(code, [node("a")])
                rows = [row(f"k-{k}", kind=k, state="auto_approved" if i % 2 else "needs_review") for i, k in enumerate(KINDS)]
                rows += [row("s-safety", state="needs_review", safety=True),
                         row("s-approved", state="approved", decided_by=BIG_USER, decided_at=DECIDED_AT),
                         row("s-rejected", state="rejected", decided_by=7, decided_at=DECIDED_AT),
                         row("m-many", kind="point", confidence=0.85, metric_suggestions=["humidity", "temperature"],
                             asset_candidates=[{"asset_id": 11, "score": 1.0}, {"asset_id": 12, "score": 0.833}]),
                         row("m-empty", kind="point", confidence=1, metric_suggestions=[])]
                conn = _Db(driver).connection()
                try:
                    with conn.cursor() as cur:
                        made = db_api.insert_class_run(cur, sid, run.run_id, self.building, True,
                                                       {"nodes": len(rows), "auto_approved": 4, "needs_review": len(rows) - 4})
                        db_api.insert_proposals(cur, made["class_run_id"], rows)
                        self.assertEqual(db_api.latest_class_run(cur, sid)["class_run_id"], made["class_run_id"])   # not yet committed: same session
                        conn.commit()
                    with conn.cursor() as cur:
                        latest = db_api.latest_class_run(cur, sid)
                        self.assertEqual((latest["run_id"], latest["building_id"], latest["multi_building"], latest["node_count"],
                                          latest["auto_approved_count"], latest["needs_review_count"]),
                                         (run.run_id, self.building, True, len(rows), 4, len(rows) - 4))
                        got = {p["external_id"]: p for p in db_api.class_proposals(cur, made["class_run_id"], None)}
                        self.assertEqual(sorted(got), sorted(r["external_id"] for r in rows))
                        self.assertEqual([p["external_id"] for p in db_api.class_proposals(cur, made["class_run_id"], None)],
                                         sorted(got))                                                     # ORDER BY external_id
                        for k in KINDS:
                            self.assertEqual(got[f"k-{k}"]["kind"], k)
                        self.assertTrue(got["s-safety"]["safety"])
                        self.assertEqual(list(got["m-many"]["metric_suggestions"]), ["humidity", "temperature"])
                        self.assertEqual(list(got["m-empty"]["metric_suggestions"]), [])
                        self.assertEqual(got["m-many"]["asset_candidates"], [{"asset_id": 11, "score": 1.0}, {"asset_id": 12, "score": 0.833}])
                        self.assertEqual((got["m-many"]["confidence"], got["m-empty"]["confidence"]), (0.85, 1.0))
                        self.assertEqual((got["s-approved"]["decided_by"], got["s-approved"]["decided_at"]), (BIG_USER, DECIDED_AT))
                        self.assertEqual(got["s-rejected"]["state"], "rejected")
                        for state in ("auto_approved", "needs_review", "approved", "rejected"):
                            only = db_api.class_proposals(cur, made["class_run_id"], state)
                            self.assertEqual({p["external_id"] for p in only}, {e for e, p in got.items() if p["state"] == state}, state)
                            self.assertTrue(only)
                        self.assertEqual(db_api.class_proposals(cur, made["class_run_id"], "nope"), [])
                finally:
                    conn.close()
                self.assertEqual(self.box.proposals(code, "approved")[0].decided_by, BIG_USER)               # and through the box

    # ------------------------------------------------------------------ 3. CHECK constraints
    def test_3_the_table_checks_reject_bad_rows(self):
        sid, code, run_id, made = self.classified([node("a")])
        bad = {"approved without decided_by": row("b2", state="approved", decided_at=DECIDED_AT),
               "approved without decided_at": row("b3", state="approved", decided_by=1),
               "rejected without both": row("b4", state="rejected"),
               "decided but needs_review": row("b5", decided_by=1, decided_at=DECIDED_AT),
               "invalid kind": row("b6", kind="chiller"),
               "invalid state": row("b7", state="maybe"),
               "confidence above 1": row("b8", confidence=1.5),
               "empty reason": row("b9", reason="")}
        for driver in DRIVERS:
            for label, r in bad.items():
                with self.subTest(driver=driver, case=label):
                    conn = _Db(driver).connection()
                    try:
                        with self.assertRaises(CHECK_VIOLATIONS):
                            with conn.cursor() as cur:
                                db_api.insert_proposals(cur, made.class_run_id, [r])
                    finally:
                        conn.rollback()
                        conn.close()
        self.assertEqual(len(self.box.proposals(code)), 1)                                                   # nothing was stored
        with self.db.connection() as conn, conn.cursor() as cur:                                            # the same row, valid, goes in
            db_api.insert_proposals(cur, made.class_run_id, [row("ok-auto", kind="equipment", state="auto_approved")])
            conn.commit()
        self.assertEqual(len(self.box.proposals(code)), 2)

    def test_3b_migration_030_lets_a_safety_row_be_auto_approved(self):
        self.assertEqual(self.one("SELECT count(*) AS n FROM schema_migrations WHERE version='030_discovery_safety_auto_approved'")["n"], 1)
        _, code, _, made = self.classified([node("a")])
        with self.db.connection() as conn, conn.cursor() as cur:
            db_api.insert_proposals(cur, made.class_run_id, [row("s-auto", kind="equipment", state="auto_approved", safety=True)])
            conn.commit()
        got = self.by_id(code)["s-auto"]
        self.assertEqual((got.state, got.safety, got.decided_by), ("auto_approved", True, None))

    # ------------------------------------------------------------------ 4. decisions
    def test_4_a_decision_records_the_user_and_a_second_decision_gets_409(self):
        sid, code, _, made = self.classified([node("a"), RawNode("fire", None, "weird", "Smoke Lobby", "/fire", 0, True)])
        props = self.by_id(code)
        self.assertEqual((props["a"].state, props["a"].safety, props["fire"].state, props["fire"].safety), ("needs_review", False, "needs_review", True))   # fire: a weak safety node (below 0.85) still needs a person
        done = self.box.decide(props["a"].proposal_id, True, BIG_USER)
        self.assertEqual((done.state, done.decided_by), ("approved", BIG_USER))
        self.assertIsNotNone(done.decided_at)
        self.assertEqual(self.one("SELECT decided_by FROM discovery_proposals WHERE proposal_id=%s", props["a"].proposal_id)["decided_by"], BIG_USER)
        for second in (True, False):
            with self.assertRaises(DiscoveryError) as err:
                self.box.decide(props["a"].proposal_id, second, 9)
            self.assertEqual((err.exception.status, err.exception.code), (409, "PROPOSAL_NOT_REVIEWABLE"))
        self.assertEqual(self.by_id(code)["a"].decided_by, BIG_USER)                                         # the first decision stands
        with self.assertRaises(DiscoveryError) as missing:
            self.box.decide(2**62, True, 1)
        self.assertEqual(missing.exception.code, "PROPOSAL_NOT_FOUND")
        rejected = self.box.decide(props["fire"].proposal_id, False, 5)                                      # a safety node can be decided by a user
        self.assertEqual((rejected.state, rejected.decided_by, rejected.safety), ("rejected", 5, True))
        self.assertEqual([p.external_id for p in self.box.proposals(code, "needs_review")], [])

    def test_4b_an_auto_approved_proposal_cannot_be_decided(self):
        _, code, _, _ = self.classified([RawNode("b", None, "building", "Tower", "/b", 0, True)])
        auto = self.by_id(code)["b"]
        self.assertEqual(auto.state, "auto_approved")
        with self.assertRaises(DiscoveryError) as err:
            self.box.decide(auto.proposal_id, False, 1)
        self.assertEqual(err.exception.code, "PROPOSAL_NOT_REVIEWABLE")

    def test_4c_the_row_lock_makes_the_second_decision_wait_and_then_lose(self):
        _, code, _, _ = self.classified([node("a")])
        pid = self.by_id(code)["a"].proposal_id
        holder = self.db.connection()
        try:
            cur = holder.cursor()
            self.assertEqual(db_api.lock_proposal(cur, pid)["state"], "needs_review")   # an open decision holds FOR UPDATE
            done, result = threading.Event(), {}

            def second():
                try:
                    self.box.decide(pid, True, 2)
                except DiscoveryError as exc:
                    result["err"] = exc
                done.set()
            worker = threading.Thread(target=second)
            worker.start()
            self.assertFalse(done.wait(2.0), "the second decision must wait for the row lock")
            self.assertEqual(db_api.set_proposal_state(cur, pid, "rejected", 1)["state"], "rejected")
            self.assertEqual(db_api.set_proposal_state(cur, pid, "approved", 3), {})                         # conditional UPDATE: nothing to change
            holder.commit()
        finally:
            holder.close()
        worker.join(30)
        self.assertTrue(done.is_set())
        self.assertEqual((result["err"].status, result["err"].code), (409, "PROPOSAL_NOT_REVIEWABLE"))
        final = self.by_id(code)["a"]
        self.assertEqual((final.state, final.decided_by), ("rejected", 1))

    # ------------------------------------------------------------------ 5. carry-over
    def test_5_decisions_carry_over_unless_the_kind_changed(self):
        sid, code, _, first = self.classified([node("x1"), node("x2")])
        ids = {e: p.proposal_id for e, p in self.by_id(code).items()}
        self.box.decide(ids["x1"], True, BIG_USER)
        self.box.decide(ids["x2"], False, 6)
        with self.db.connection() as conn, conn.cursor() as cur:
            kept = {d["external_id"]: d for d in db_api.decided_proposals(cur, first.class_run_id)}
        self.assertEqual({e: (d["kind"], d["state"], d["decided_by"]) for e, d in kept.items()},
                         {"x1": ("unknown", "approved", BIG_USER), "x2": ("unknown", "rejected", 6)})
        self.assertIsNotNone(kept["x1"]["decided_at"])
        second = self.box.classify_latest(code)                                                              # same discovery run, same kinds
        self.assertGreater(second.class_run_id, first.class_run_id)
        again = self.by_id(code)
        self.assertEqual((again["x1"].state, again["x1"].decided_by, again["x2"].state, again["x2"].decided_by),
                         ("approved", BIG_USER, "rejected", 6))
        self.assertEqual(again["x1"].decided_at, kept["x1"]["decided_at"])
        self.box.run_discovery_from_nodes(code, [node("x1"), node("x2"), node("x1c", "x1")])                # x1 gets a child: unknown -> folder
        third = self.box.classify_latest(code)
        changed = self.by_id(code)
        self.assertEqual((changed["x1"].kind, changed["x1"].state, changed["x1"].decided_by, changed["x1"].decided_at), ("folder", "needs_review", None, None))
        self.assertEqual((changed["x2"].state, changed["x2"].decided_by), ("rejected", 6))                  # kind unchanged: kept
        self.assertEqual(changed["x1c"].state, "needs_review")
        self.assertEqual(third.node_count, 3)

    # ------------------------------------------------------------------ 6. retention
    def test_6_retention_keeps_the_newest_20_class_runs_and_deletes_nothing_else(self):
        sid, code, run_id, first = self.classified([node("a"), node("b", "a")])
        _, other_code, _, _ = self.classified([node("z")])
        made = [first.class_run_id] + [self.box.classify_latest(code).class_run_id for _ in range(21)]
        self.assertEqual(len(made), 22)
        kept = [r["class_run_id"] for r in self._all("SELECT class_run_id FROM discovery_class_runs WHERE source_id=%s ORDER BY class_run_id", sid)]
        self.assertEqual(kept, sorted(made)[-20:])
        self.assertEqual(self._all("SELECT 1 FROM discovery_proposals WHERE class_run_id = ANY(%s)", sorted(made)[:2]), [])
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_proposals WHERE class_run_id = ANY(%s)", kept)["n"], 40)   # 2 per kept run
        # nothing but class runs and proposals was deleted
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_runs WHERE source_id=%s", sid)["n"], 1)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_raw_nodes WHERE run_id=%s", run_id)["n"], 2)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_tree_nodes WHERE run_id=%s", run_id)["n"], 2)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_audit WHERE run_id=%s AND action='classified'", run_id)["n"], 22)
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_audit WHERE run_id=%s", run_id)["n"], 22 + 1)   # + the discovery run's own
        self.assertEqual(self.one("SELECT count(*) AS n FROM discovery_class_runs WHERE source_id=(SELECT source_id FROM data_sources WHERE source_code=%s)",
                                  other_code)["n"], 1)                                                       # another source is untouched
        self.assertEqual(self.box.proposals(other_code)[0].external_id, "z")
        self.assertEqual(self.box.proposals(code)[0].external_id, "a")                                       # the newest run is the one listed

    def _all(self, sql, *params):
        with self.db.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    # ------------------------------------------------------------------ 7. audit rows
    def test_7_classification_and_decision_write_an_audit_row(self):
        _, code, run_id, made = self.classified([node("a"), RawNode("b", None, "building", "Tower", "/b", 0, True)])
        audit = self.one("SELECT actor, action, message, counts FROM discovery_audit WHERE run_id=%s AND action='classified'", run_id)
        self.assertEqual((audit["actor"], audit["message"]), ("discovery", "auto-approved by discovery"))                 # one line was auto-approved
        self.assertEqual(audit["counts"], {"nodes": 2, "auto_approved": 1, "needs_review": 1, "safety": 0})
        self.assertNotIn("Tower", str(audit["counts"]))
        pid = self.by_id(code)["a"].proposal_id
        self.box.decide(pid, True, BIG_USER)
        dec = self.one("SELECT actor, action, message, counts FROM discovery_audit WHERE run_id=%s AND action='proposal_approved'", run_id)
        self.assertEqual((dec["actor"], dec["message"]), (f"user:{BIG_USER}", "approved by user"))
        self.assertEqual(dec["counts"], {"proposal_id": pid, "user_id": BIG_USER, "class_run_id": made.class_run_id, "external_id": "a", "safety": False})
        _, code2, run2, _ = self.classified([node("q")])                                                     # nothing auto-approved: no such claim
        self.assertEqual(self.one("SELECT message FROM discovery_audit WHERE run_id=%s AND action='classified'", run2)["message"], "classified by discovery")

    # ------------------------------------------------------------------ 8. matching read
    def test_8_building_assets_are_the_source_buildings_only_and_capped(self):
        if not self.assets:
            self.skipTest("the seed has no asset in the first building")
        with self.db.connection() as conn, conn.cursor() as cur:
            ids = [a["asset_id"] for a in db_api.building_assets(cur, self.building)]
            self.assertEqual(ids, sorted(ids))
            self.assertTrue(set(a["asset_id"] for a in self.assets) <= set(ids))
            cur.execute("SELECT a.asset_id FROM assets a JOIN locations l USING (location_id) WHERE l.building_id <> %s", (self.building,))
            foreign = {r["asset_id"] for r in cur.fetchall()}
            self.assertFalse(foreign & set(ids))                                                             # no asset of another building
            if self.other_building is not None:
                theirs = {a["asset_id"] for a in db_api.building_assets(cur, self.other_building)}
                self.assertFalse(theirs & set(ids))
            with mock.patch.object(discovery_class_rows, "MAX_BUILDING_ASSETS", 1):                         # the cap is a SQL LIMIT
                self.assertEqual(len(db_api.building_assets(cur, self.building)), 1)
            self.assertEqual(db_api.building_assets(cur, -1), [])
            sid, _ = self.new_source()
            self.assertEqual((db_api.source_building_id(cur, sid), db_api.source_building_id(cur, -1)), (self.building, None))
            conn.commit()
        target = self.assets[0]
        _, code, _, made = self.classified([RawNode("eq", None, "pump", target["name"], "/eq", 1, True)])
        got = self.by_id(code)["eq"]
        self.assertEqual((got.kind, made.building_id), ("equipment", self.building))
        found = {c.asset_id: c.score for c in got.asset_candidates}
        self.assertEqual(found.get(target["asset_id"]), 1.0)                                                 # the exact name is a candidate
        self.assertLessEqual(len(found), 3)
        self.assertTrue(set(found) <= set(ids))                                                              # and only of this building

    # ------------------------------------------------------------------ 9. no Core write
    def test_9_classification_and_decisions_change_no_core_row(self):
        sid, code = self.new_source()
        before = self.core_snapshot(sid)
        name = self.assets[0]["name"] if self.assets else "Chiller 1"
        self.box.run_discovery_from_nodes(code, [node("a"), RawNode("eq", None, "pump", name, "/eq", 1, True),
                                                 RawNode("b", None, "building", "Tower", "/b", 0, True)])
        made = self.box.classify_latest(code)
        for p in self.box.proposals(code, "needs_review"):
            self.box.decide(p.proposal_id, True, 3)
        self.box.classify_latest(code)
        self.assertEqual(made.building_id, self.building)
        self.assertEqual(self.core_snapshot(sid), before)


if __name__ == "__main__":
    unittest.main()
