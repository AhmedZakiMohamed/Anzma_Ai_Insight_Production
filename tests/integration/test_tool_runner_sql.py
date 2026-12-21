"""Task 4: register_default_tools + run_tool against PostgreSQL 16 / psycopg 3, only in a disposable Compose runner.

Every test builds its own database from the base seed + migrations, like the other tool integration suites.
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.boxes.analytics.impl.tools import maintenance_candidates as mc
from app.boxes.analytics.impl.tools.default_tools import register_default_tools
from app.boxes.analytics.impl.tools.envelope import EnvelopeBuilder, EvidenceRef, Row
from app.boxes.analytics.impl.tools.production_coverage import AttestedCoverageProvider, CoverageAttestation, StaticCoverageStore
from app.boxes.analytics.impl.tools.registry import ToolRegistry
from app.boxes.analytics.impl.tools.spec import ToolSpec
from app.boxes.analytics.impl.readonly import readonly_cursor
from app.boxes.analytics.impl.tool_runner import AuthContext, run_tool

ROOT = Path(__file__).resolve().parents[2]
HOST = os.environ.get("PGHOST", "")
PORT = os.environ.get("PGPORT", "5432")
USER = os.environ.get("PGUSER", "postgres")
PASSWORD = os.environ["PGPASSWORD"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
PRE_013 = ["003_incidents", "004_chat_views", "005_alert_uniqueness", "006_ingestion_foundation",
           "007_event_source_identity", "008_ingestion_contract_conformance", "009_freshness_expectations",
           "010_data_gap_lifecycle", "011_source_liveness", "012_asset_state_shadow"]
NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
MAIN, ANNEX = "MAIN-TOWER", "DATA-CENTER-ANNEX"
APPROVED = mc.approve_policy(mc.DEFAULT_SCORING_POLICY, approved_by="Test owner",
                             approved_at=datetime(2026, 11, 30, tzinfo=timezone.utc), reference="TEST-APPROVAL-1")
MAINT_ARGS = {"building": MAIN, "start": "2026-11-25", "end": "2026-11-25"}
DOORS_ARGS = {"building": MAIN, "start": "2026-11-02", "end": "2026-11-02"}


def attest(source_code, building=MAIN):
    return CoverageAttestation(
        building_code=building, source_code=source_code, supports_history_events=True,
        supports_history_telemetry=True, retrieval_confirmed_complete=True,
        covered_from=datetime(2026, 10, 1, tzinfo=timezone.utc), covered_to=datetime(2026, 11, 26, tzinfo=timezone.utc),
        data_as_of=datetime(2026, 11, 25, 23, tzinfo=timezone.utc), attested_by="Integration test",
        attested_at=datetime(2026, 11, 26, 1, tzinfo=timezone.utc), reference="IT-COVERAGE-1")


def provider(*sources):
    return AttestedCoverageProvider(StaticCoverageStore(attest(code) for code in sources), clock=lambda: NOW)


class ToolRunnerPostgresTests(unittest.TestCase):
    def setUp(self):
        if not HOST or HOST in LOCAL_HOSTS:
            self.fail("Run only inside an isolated Compose runner with PGHOST=db; host database connections are forbidden.")
        self.database = f"anzma_runner_{uuid4().hex[:10]}"
        self.admin = psycopg.connect(host=HOST, port=PORT, dbname="postgres", user=USER, password=PASSWORD, autocommit=True)
        self.admin.execute(f'CREATE DATABASE "{self.database}"')
        self.conn = psycopg.connect(host=HOST, port=PORT, dbname=self.database, user=USER, password=PASSWORD,
                                    autocommit=True, row_factory=dict_row)
        self.addCleanup(self.cleanup_database)
        for name in ["anzma_schema", "anzma_demo_seed", *PRE_013]:
            path = ROOT / (f"db/init/{name}.sql" if name.startswith("anzma_") else f"db/migrations/{name}.sql")
            self.conn.execute(path.read_text(encoding="utf-8"))
        env = dict(os.environ, PGDATABASE=self.database)
        run = subprocess.run([sys.executable, str(ROOT / "scripts/apply_migrations.py"), "--yes"],
                             cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.opened = 0
        self.seed()

    def cleanup_database(self):
        self.conn.close()
        self.admin.execute(f'DROP DATABASE IF EXISTS "{self.database}" WITH (FORCE)')
        self.admin.close()

    # ------------------------------------------------------------------------------------------------ data
    def seed(self):
        q = lambda sql, *a: self.conn.execute(sql, a).fetchone()
        self.conn.execute("UPDATE buildings SET timezone='Africa/Cairo' WHERE building_code='MAIN-TOWER'")
        self.building_id = q("SELECT building_id FROM buildings WHERE building_code='MAIN-TOWER'")["building_id"]
        annex_id = q("SELECT building_id FROM buildings WHERE building_code='DATA-CENTER-ANNEX'")["building_id"]
        location = q("SELECT location_id FROM locations WHERE building_id=%s ORDER BY location_id LIMIT 1", self.building_id)["location_id"]
        annex_location = q("SELECT location_id FROM locations WHERE building_id=%s ORDER BY location_id LIMIT 1", annex_id)["location_id"]
        system = lambda code: q("SELECT system_type_id FROM system_types WHERE code=%s", code)["system_type_id"]
        event_type = lambda name: q("SELECT event_type_id FROM event_types WHERE name=%s", name)["event_type_id"]
        source = lambda code, building: q("""INSERT INTO data_sources(source_code,building_id,connector_name,connector_version)
                                            VALUES (%s,%s,'it','1') RETURNING source_id""", code, building)["source_id"]
        asset = lambda code, system_code, location_id, kind: q(
            """INSERT INTO assets(asset_code,name,asset_type,system_type_id,location_id) VALUES (%s,%s,%s,%s,%s)
               RETURNING asset_id""", code, code, kind, system(system_code), location_id)["asset_id"]
        event = lambda asset_id, name, ts, source_id, ident: q(
            """INSERT INTO event_records(asset_id,event_type_id,ts,severity,source_id,source_event_id)
               VALUES (%s,%s,%s,'info',%s,%s) RETURNING event_id""", asset_id, event_type(name), ts, source_id, ident)["event_id"]
        link = lambda src, ext, asset_id: self.conn.execute(
            "INSERT INTO asset_external_ids(source_id,external_id,asset_id) VALUES (%s,%s,%s)", (src, ext, asset_id))

        # maintenance: an HVAC unit with two faults and a warm reading (score 60 once approved and covered)
        s_maint = source("RT-MAINT", self.building_id)
        ahu = asset("RT-AHU", "HVAC", location, "device")
        link(s_maint, "EXT-AHU", ahu)
        for i, ts in enumerate(("2026-11-25T12:00:00Z", "2026-11-25T13:00:00Z"), 1):
            event(ahu, "hvac_fault", ts, s_maint, f"RT-FAULT-{i}")
        metric = q("SELECT metric_id FROM metric_types WHERE name='temperature' AND unit='C'")["metric_id"]
        self.telemetry_id = q("""INSERT INTO telemetry_records(asset_id,metric_id,ts,value,quality,source_id)
                                 VALUES (%s,%s,'2026-11-25T14:00:00Z',30.5,'GOOD',%s) RETURNING telemetry_id""",
                              ahu, metric, s_maint)["telemetry_id"]
        # offline sessions: a switch that went down for an hour (also feeds maintenance availability reuse)
        s_net = source("RT-NET", self.building_id)
        switch = asset("RT-SW", "NETWORKING", location, "device")
        link(s_net, "EXT-SW", switch)
        for name, ts, ident in (("link_up", "2026-11-24T12:00:00Z", "SW-UP-0"), ("link_down", "2026-11-25T10:00:00Z", "SW-DOWN-1"),
                                ("link_up", "2026-11-25T11:00:00Z", "SW-UP-1")):
            event(switch, name, ts, s_net, ident)
        bandwidth = q("SELECT metric_id FROM metric_types WHERE name='bandwidth_util' AND unit=%s", "%")["metric_id"]
        self.conn.execute("""INSERT INTO telemetry_records(asset_id,metric_id,ts,value,quality,source_id)
                             VALUES (%s,%s,'2026-11-25T14:00:00Z',85.0,'GOOD',%s)""", (switch, bandwidth, s_net))
        # doors: two openings in MAIN-TOWER after hours on 2026-11-02, one in the ANNEX that must never leak
        s_doors = source("RT-DOORS", self.building_id)
        door = asset("RT-DOOR-1", "ACCESS_CONTROL", location, "door_reader")
        link(s_doors, "EXT-DOOR-1", door)
        for ts, ident in (("2026-11-02T20:00:00Z", "D1"), ("2026-11-02T20:30:00Z", "D2")):
            event(door, "door_opened", ts, s_doors, ident)
        s_annex = source("RT-ANNEX", annex_id)
        annex_door = asset("RT-DOOR-ANNEX", "ACCESS_CONTROL", annex_location, "door_reader")
        link(s_annex, "EXT-DOOR-ANNEX", annex_door)
        self.annex_event_id = event(annex_door, "door_opened", "2026-11-02T20:10:00Z", s_annex, "A1")

    SOURCES = ("RT-MAINT", "RT-NET", "RT-DOORS")

    # ------------------------------------------------------------------------------------------- plumbing
    @contextmanager
    def factory(self):
        """What a production factory yields: a dict-row cursor in a READ ONLY transaction. Counts how often it is used."""
        self.opened += 1
        self.conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        yield self.conn.cursor()

    def registry(self, *, coverage=True, policy=APPROVED):
        registry = ToolRegistry()
        register_default_tools(registry, cursor_factory=self.factory,
                               coverage_provider=provider(*self.SOURCES) if coverage else provider(),
                               confirmed_timezone_buildings=frozenset({MAIN}), scoring_policy=policy, clock=lambda: NOW)
        return registry

    def call(self, name, args, *codes, registry=None, **kw):
        return run_tool(name, args, AuthContext("integration-test", frozenset(codes or (MAIN,))),
                        registry=registry or self.registry(), evidence_cursor_factory=self.factory, **kw).to_dict()

    def assert_evidence_or_reason(self, result):
        """The closing criterion of Task 4, applied to any run_tool result."""
        if result["status"] in ("COMPLETE", "PARTIAL"):
            for row in result["rows"]:
                self.assertTrue(row["evidence_refs"], row)
        else:
            self.assertEqual(result["rows"], [])
            self.assertTrue(result["limitations"] and result["limitations"][0]["message"])

    # ------------------------------------------------------------------------------------------- happy path
    def test_three_tools_run_through_run_tool_and_every_row_has_verified_evidence(self):
        registry = self.registry()
        maint = self.call("maintenance.candidates", {**MAINT_ARGS, "systems": ["HVAC"]}, registry=registry)
        self.assertEqual(maint["status"], "COMPLETE")
        row = maint["rows"][0]
        self.assertEqual((row["asset_code"], row["score"], row["priority"], row["rank_within_profile"]),
                         ("RT-AHU", 60.0, "MEDIUM", 1))
        self.assertEqual({ref["kind"] for ref in row["evidence_refs"]}, {"event_record", "telemetry_record"})
        devices = self.call("devices.offline_frequency", MAINT_ARGS, registry=registry)
        self.assertIn("RT-SW", {r["asset_code"] for r in devices["rows"]})
        doors = self.call("doors.after_hours", DOORS_ARGS, registry=registry)
        self.assertEqual({r["asset_code"]: r["opening_count"] for r in doors["rows"]}, {"RT-DOOR-1": 2})
        for result in (maint, devices, doors):
            self.assertNotEqual(result["status"], "CANNOT_COMPUTE")
            self.assert_evidence_or_reason(result)

    def test_each_call_resolves_evidence_in_a_second_read_only_session(self):
        self.call("doors.after_hours", DOORS_ARGS)
        self.assertEqual(self.opened, 2)                      # the tool's cursor + the evidence check's cursor

    def test_registry_is_reachable_through_the_model_facing_name(self):
        result = self.call("doors__after_hours", DOORS_ARGS)
        self.assertEqual(result["tool"], "doors.after_hours")
        self.assert_evidence_or_reason(result)

    # --------------------------------------------------------------------------------- unauthorized building
    def test_unauthorized_building_is_refused_before_any_sql_runs(self):
        registry = self.registry()
        self.opened = 0
        for name, args in (("maintenance.candidates", MAINT_ARGS), ("devices.offline_frequency", MAINT_ARGS),
                           ("doors.after_hours", DOORS_ARGS)):
            result = self.call(name, args, ANNEX, registry=registry)            # authorized for the other building
            self.assertEqual(result["status"], "CANNOT_COMPUTE")
            self.assertEqual([lim["code"] for lim in result["limitations"]], ["BUILDING_NOT_AUTHORIZED"])
            self.assertEqual(result["rows"], [])
        self.assertEqual(self.opened, 0)
        none_allowed = run_tool("doors.after_hours", DOORS_ARGS, AuthContext("nobody", frozenset()), registry=registry,
                                evidence_cursor_factory=self.factory).to_dict()
        self.assertEqual(none_allowed["limitations"][0]["code"], "BUILDING_NOT_AUTHORIZED")
        no_context = run_tool("doors.after_hours", DOORS_ARGS, None, registry=registry,
                              evidence_cursor_factory=self.factory).to_dict()
        self.assertEqual(no_context["limitations"][0]["code"], "BUILDING_NOT_AUTHORIZED")
        self.assertEqual(self.opened, 0)
        with self.assertRaises(ValueError):
            AuthContext("x", "MAIN-TOWER")

    def test_the_annex_is_returned_only_to_a_caller_authorized_for_it(self):
        annex_args = {**DOORS_ARGS, "building": ANNEX}
        denied = self.call("doors.after_hours", annex_args, MAIN)
        self.assertEqual(denied["limitations"][0]["code"], "BUILDING_NOT_AUTHORIZED")
        self.assertNotIn("RT-DOOR-ANNEX", str(denied))
        allowed = self.call("doors.after_hours", annex_args, ANNEX)
        self.assertEqual({r["asset_code"] for r in allowed["rows"]}, {"RT-DOOR-ANNEX"})
        self.assert_evidence_or_reason(allowed)

    # --------------------------------------------------------------------------------------- missing data
    def test_missing_coverage_withholds_scores_but_keeps_verified_evidence(self):
        result = self.call("maintenance.candidates", {**MAINT_ARGS, "systems": ["HVAC"]}, registry=self.registry(coverage=False))
        self.assertEqual(result["status"], "PARTIAL")
        row = result["rows"][0]
        self.assertIsNone(row["score"])
        self.assertEqual((row["priority"], row["fault_count"]), ("INSUFFICIENT_DATA", 2))
        self.assertIn("COMPLETION_NOT_CONFIRMED", {lim["code"] for lim in result["limitations"]})
        self.assert_evidence_or_reason(result)

    def test_default_policy_keeps_the_score_locked_even_with_full_coverage(self):
        result = self.call("maintenance.candidates", {**MAINT_ARGS, "systems": ["HVAC"]},
                           registry=self.registry(policy=mc.DEFAULT_SCORING_POLICY))
        self.assertEqual(result["status"], "PARTIAL")
        row = result["rows"][0]
        self.assertEqual((row["score"], row["priority"], row["rank_within_profile"]), (None, "SCORE_LOCKED", None))
        self.assertIn("POLICY_NOT_APPROVED", {lim["code"] for lim in result["limitations"]})
        self.assert_evidence_or_reason(result)

    def test_missing_arguments_and_unknown_building_give_a_reason_not_an_error(self):
        registry = self.registry()
        missing = self.call("maintenance.candidates", {"building": MAIN}, registry=registry)
        self.assertEqual(missing["limitations"][0]["code"], "INVALID_PARAMETER")
        ghost = self.call("maintenance.candidates", {**MAINT_ARGS, "building": "GHOST"}, "GHOST", registry=registry)
        self.assertEqual((ghost["status"], ghost["limitations"][0]["code"]), ("CANNOT_COMPUTE", "INVALID_PARAMETER"))
        quiet = self.call("doors.after_hours", {**DOORS_ARGS, "start": "2025-01-01", "end": "2025-01-01"}, registry=registry)
        self.assertEqual(quiet["rows"], [])                   # no events that day: an empty answer, still with limitations
        self.assertTrue(quiet["limitations"] or quiet["complete"])

    # -------------------------------------------------------------------------------- result without evidence
    def tampered_registry(self, build_row):
        def handler(**arguments):
            return EnvelopeBuilder(tool="tamper.tool", query_version="1", parameters=arguments, data_as_of=NOW,
                                   columns=("building_code", "asset_code"),
                                   rows=(build_row(arguments),)).build()
        schema = {"type": "object", "properties": {"building": {"type": "string"}}, "required": ["building"]}
        return ToolRegistry([ToolSpec("tamper.tool", "Returns what the test tells it to.", schema, handler, "1")])

    def test_rows_without_evidence_are_refused(self):
        registry = self.tampered_registry(lambda a: Row({"building_code": a["building"], "asset_code": "X"}, ()))
        result = self.call("tamper.tool", {"building": MAIN}, registry=registry)
        self.assertEqual((result["status"], result["rows"]), ("CANNOT_COMPUTE", []))
        self.assertEqual(result["limitations"][0]["code"], "EVIDENCE_MISSING")

    def test_evidence_that_does_not_exist_or_belongs_to_another_building_is_refused(self):
        for bad_id, label in ((str(2 ** 40), "dangling"), (str(self.annex_event_id), "other building")):
            registry = self.tampered_registry(lambda a, i=bad_id: Row(
                {"building_code": a["building"], "asset_code": "X"}, (EvidenceRef("event_record", i),)))
            result = self.call("tamper.tool", {"building": MAIN}, registry=registry)
            self.assertEqual((result["status"], result["rows"]), ("CANNOT_COMPUTE", []), label)
            self.assertEqual(result["limitations"][0]["code"], "EVIDENCE_NOT_VERIFIED", label)

    def test_evidence_with_an_altered_value_is_refused(self):
        registry = self.tampered_registry(lambda a: Row(
            {"building_code": a["building"], "asset_code": "X"},
            (EvidenceRef("telemetry_record", str(self.telemetry_id), metric_code="temperature", value=99.9, unit="C"),)))
        result = self.call("tamper.tool", {"building": MAIN}, registry=registry)
        self.assertEqual(result["limitations"][0]["code"], "EVIDENCE_NOT_VERIFIED")
        self.assertIn("EVIDENCE_VALUE_MISMATCH", result["limitations"][0]["details"]["issues"])

    # ------------------------------------------------------------------------------------ production wiring
    def test_production_defaults_end_to_end(self):
        """No injected factories: register_default_tools() and run_tool() use the real read-only cursor factory."""
        env = {"PGHOST": HOST, "PGPORT": PORT, "PGUSER": USER, "PGPASSWORD": PASSWORD, "PGDATABASE": self.database}
        with mock.patch.dict(os.environ, env):
            registry = ToolRegistry()
            register_default_tools(registry, coverage_provider=provider(*self.SOURCES), scoring_policy=APPROVED,
                                   confirmed_timezone_buildings=frozenset({MAIN}), clock=lambda: NOW)
            result = run_tool("maintenance.candidates", {**MAINT_ARGS, "systems": ["HVAC"]},
                              AuthContext("prod-like", frozenset({MAIN})), registry=registry).to_dict()
            self.assertEqual((result["status"], result["rows"][0]["score"]), ("COMPLETE", 60.0))
            refused = run_tool("maintenance.candidates", MAINT_ARGS, AuthContext("prod-like", frozenset({ANNEX})),
                               registry=registry).to_dict()
            self.assertEqual(refused["limitations"][0]["code"], "BUILDING_NOT_AUTHORIZED")

    def test_readonly_cursor_is_really_read_only_and_time_boxed(self):
        env = {"PGHOST": HOST, "PGPORT": PORT, "PGUSER": USER, "PGPASSWORD": PASSWORD, "PGDATABASE": self.database}
        with mock.patch.dict(os.environ, env):
            with readonly_cursor() as cur:
                self.assertEqual(cur.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"], "on")
                self.assertEqual(cur.execute("SHOW statement_timeout").fetchone()["statement_timeout"], "15s")
                self.assertEqual(cur.execute("SHOW TimeZone").fetchone()["TimeZone"], "UTC")
                with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                    cur.execute("UPDATE buildings SET name = name")
            with self.assertRaises(ValueError):
                with readonly_cursor(0):
                    pass


if __name__ == "__main__":
    unittest.main()
