"""Migration 031 (canonical metric catalogue v2) on disposable databases only: backward compatibility, idempotency, constraints.

Each test builds its own database from the base seed + migrations 003-012, records the pre-migration state, then lets the real
runner (scripts/apply_migrations.py) apply 013-031, exactly like test_event_catalogue_migration.py.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

import psycopg
from psycopg import errors

from connectors.engine import units as cat

ROOT = Path(__file__).resolve().parents[2]
HOST = os.environ.get("PGHOST", "127.0.0.1")
PORT = os.environ.get("PGPORT", "5432")
USER = os.environ.get("PGUSER", "postgres")
PASSWORD = os.environ["PGPASSWORD"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
PRE_013 = ["003_incidents", "004_chat_views", "005_alert_uniqueness", "006_ingestion_foundation",
           "007_event_source_identity", "008_ingestion_contract_conformance", "009_freshness_expectations",
           "010_data_gap_lifecycle", "011_source_liveness", "012_asset_state_shadow"]
MIGRATION = ROOT / "db/migrations/031_metric_catalogue_v2.sql"
NEW = ("energy_kwh", "chilled_water_flow", "differential_pressure", "valve_position", "co2_concentration")


class MetricCatalogueMigrationTests(unittest.TestCase):
    def setUp(self):
        self.database = f"anzma_metric_catalogue_{uuid4().hex[:10]}"
        self.admin = psycopg.connect(host=HOST, port=PORT, dbname="postgres", user=USER, password=PASSWORD, autocommit=True)
        self.admin.execute(f'CREATE DATABASE "{self.database}"')
        self.conn = psycopg.connect(host=HOST, port=PORT, dbname=self.database, user=USER, password=PASSWORD, autocommit=True)
        for name in ["base", *PRE_013]:
            path = (ROOT / "db/init/anzma_schema_and_seed.sql" if name == "base" else ROOT / "db/migrations" / f"{name}.sql")
            self.conn.execute(path.read_text(encoding="utf-8"))
        self.addCleanup(self.cleanup_database)

    def cleanup_database(self):
        self.conn.close()
        self.admin.execute(f'DROP DATABASE IF EXISTS "{self.database}" WITH (FORCE)')
        self.admin.close()

    def migrate(self):
        env = os.environ.copy()
        env["PGDATABASE"] = self.database
        args = [sys.executable, str(ROOT / "scripts/apply_migrations.py"), "--yes"]
        if HOST.strip().lower() in LOCAL_HOSTS:
            args += ["--allow-host-target", self.database]
        result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def metrics(self):
        return {r[0]: r for r in self.conn.execute(
            """SELECT name, metric_id, unit, min_plausible, max_plausible, description, dimension, measurement_kind,
                      default_aggregation FROM metric_types""").fetchall()}

    def compat(self):
        return set(self.conn.execute("""SELECT m.name, st.code FROM metric_type_system_compat c JOIN metric_types m USING (metric_id)
                                        JOIN system_types st USING (system_type_id)""").fetchall())

    def test_existing_rows_telemetry_and_compat_are_untouched_and_new_rows_match_the_code(self):
        before = {r[0]: r for r in self.conn.execute(
            "SELECT name, metric_id, unit, min_plausible, max_plausible FROM metric_types").fetchall()}
        compat_before = self.compat()
        telemetry_before = self.conn.execute("SELECT count(*), coalesce(sum(value),0) FROM telemetry_records").fetchone()
        self.assertEqual(set(before), set(cat.METRIC_UNITS) - set(NEW))
        result = self.migrate()
        self.assertIn("APPLIED 031_metric_catalogue_v2", result.stdout)
        after = self.metrics()
        for name, row in before.items():                       # ids, units and (NULL) bounds of the original eight never change
            self.assertEqual(after[name][1:5], row[1:5], name)
            self.assertEqual((after[name][7], after[name][8]), ("INSTANTANEOUS", "MEAN"), name)
            self.assertTrue(after[name][5] and after[name][6], name)   # now described
        self.assertEqual(set(after), set(cat.METRIC_CATALOGUE))
        for code, d in cat.METRIC_CATALOGUE.items():
            self.assertEqual(after[code][2:], (d.unit, d.min_plausible, d.max_plausible, d.description, d.dimension, d.kind, d.aggregation), code)
        self.assertEqual(self.compat() - compat_before, {(m.code, s) for m in cat.METRICS if m.since >= 2 for s in m.systems})
        self.assertTrue(compat_before <= self.compat())
        self.assertEqual(self.conn.execute("SELECT count(*), coalesce(sum(value),0) FROM telemetry_records").fetchone(), telemetry_before)

    def test_it_is_idempotent_and_never_overwrites_an_operator_description(self):
        self.migrate()
        self.conn.execute("UPDATE metric_types SET description='operator text' WHERE name='temperature'")
        snapshot = (self.metrics(), self.compat())
        self.conn.execute(MIGRATION.read_text(encoding="utf-8"))     # a second run is a no-op
        self.assertEqual((self.metrics(), self.compat()), snapshot)
        self.assertEqual(self.metrics()["temperature"][5], "operator text")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM schema_migrations WHERE version='031_metric_catalogue_v2'").fetchone()[0], 1)

    def test_a_unit_conflict_aborts_the_migration_without_changes(self):
        self.migrate()
        self.conn.execute("DELETE FROM schema_migrations WHERE version='031_metric_catalogue_v2'")
        self.conn.execute("UPDATE metric_types SET unit='MWh' WHERE name='energy_kwh'")
        with self.assertRaises(psycopg.Error) as err:
            self.conn.execute(MIGRATION.read_text(encoding="utf-8"))
        self.assertIn("already exists with unit", str(err.exception))
        self.conn.execute("ROLLBACK") if self.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE else None
        self.assertEqual(self.conn.execute("SELECT unit FROM metric_types WHERE name='energy_kwh'").fetchone()[0], "MWh")

    def test_constraints_keep_kind_aggregation_and_cumulative_bounds_consistent(self):
        self.migrate()
        with self.assertRaises(errors.CheckViolation):             # a cumulative metric must be aggregated as a delta
            self.conn.execute("UPDATE metric_types SET default_aggregation='MEAN' WHERE name='energy_kwh'")
        with self.assertRaises(errors.CheckViolation):             # and an instantaneous one must not be
            self.conn.execute("UPDATE metric_types SET default_aggregation='DELTA' WHERE name='power_kw'")
        with self.assertRaises(errors.CheckViolation):             # a cumulative counter needs a non-negative lower bound
            self.conn.execute("UPDATE metric_types SET min_plausible=NULL WHERE name='energy_kwh'")
        with self.assertRaises(errors.CheckViolation):
            self.conn.execute("UPDATE metric_types SET measurement_kind='GAUGE' WHERE name='power_kw'")
        with self.assertRaises(errors.CheckViolation):
            self.conn.execute("INSERT INTO metric_types(name, unit, measurement_kind, default_aggregation) VALUES ('x_total','kWh','CUMULATIVE','DELTA')")


if __name__ == "__main__":
    unittest.main()
