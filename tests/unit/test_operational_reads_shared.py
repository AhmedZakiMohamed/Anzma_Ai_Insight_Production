"""Step 3: one owner per metric. No database: the shared reads are driven through fake cursors, and the structure that keeps
Chat from growing its own calculations again is checked statically. The SQL itself is proved against PostgreSQL by
tests/integration/test_chat_dashboard_parity.py."""
from __future__ import annotations

import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.boxes.analytics.impl.chat_reads import ChatReadsImpl
from app.boxes.db.impl import dashboard_core as dc
import app.boxes.db.impl.operational_reads as ops
from app.boxes.db.impl import stored_reads
from tests.fakes.shared_reads import FakeShared

ROOT = Path(__file__).resolve().parents[2]
T = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)


class Psycopg2StyleCursor:
    """``execute`` returns None (psycopg2); rows are fetched from the cursor. Scripted by a substring of the SQL."""

    def __init__(self, rows_by_marker):
        self.rows_by_marker, self.rows, self.queries = rows_by_marker, [], []
        self.connection = type("C", (), {"rollback": lambda self: None})()

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        self.rows = next((rows for marker, rows in self.rows_by_marker.items() if marker in sql), [])
        return None

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class DriverNeutralTests(unittest.TestCase):
    def test_shared_reads_work_on_a_cursor_whose_execute_returns_none(self):
        cur = Psycopg2StyleCursor({"count(DISTINCT i.incident_id)": [{"open_n": 3, "crit_n": 1}],
                                   "FROM incidents i JOIN locations il USING (location_id)\n        LEFT JOIN": [{"incident_id": 9}]})
        self.assertEqual(ops.open_incident_counts(cur, building_id=2, allowed_systems=("HVAC",)), {"open": 3, "critical": 1})
        self.assertEqual(ops.open_incident_rows(cur, building_id=None, allowed_systems=None, limit=6), [{"incident_id": 9}])
        sql, params = cur.queries[0]
        self.assertIn("il.building_id=%(building)s", sql)
        self.assertEqual(params, {"building": 2, "allowed_systems": ["HVAC"]})

    def test_building_lookup_and_window_use_the_same_adapter(self):
        cur = Psycopg2StyleCursor({"FROM buildings": [{"building_id": 7}], "MIN(ts)": [{"first_ts": T - timedelta(days=2), "last_ts": T}]})
        self.assertEqual(ops.building_id_for_code(cur, "B7"), 7)
        start, end, last = ops.overview_window(cur, 24)
        self.assertEqual((start, end, last), (T - timedelta(hours=24), T + timedelta(seconds=1), T))   # the Dashboard window


class ScopeRuleTests(unittest.TestCase):
    def test_incident_kpi_systems_is_the_dashboards_narrowing_rule(self):
        self.assertIsNone(ops.incident_kpi_systems(None, "HVAC"))                        # unrestricted: no system filter
        self.assertEqual(ops.incident_kpi_systems(("HVAC", "CCTV"), None), ("HVAC", "CCTV"))
        self.assertEqual(ops.incident_kpi_systems(("HVAC", "CCTV"), "CCTV"), ("CCTV",))
        self.assertEqual(ops.incident_kpi_systems(("HVAC",), "CCTV"), ())                # a system outside the scope: nothing

    def test_alert_record_params_default_to_no_filter(self):
        params = ops.alert_record_params()
        self.assertTrue(all(value is None for value in params.values()))
        self.assertEqual(ops.alert_record_params(statuses=["open", "acknowledged"], allowed_systems=("HVAC",))["allowed_systems"], ["HVAC"])

    def test_event_counts_sum_over_the_allowed_systems_and_never_widen(self):
        calls = []
        original = dc._alert_counts
        dc._alert_counts = lambda conn, params: calls.append(params["system"]) or {"alerts_raised": 2, "critical_alerts": 1}
        try:
            both = ops.alert_event_counts(object(), building_id=1, system_code=None, allowed_systems=("HVAC", "CCTV"), start=T, end=T)
            one = ops.alert_event_counts(object(), building_id=1, system_code="CCTV", allowed_systems=("HVAC", "CCTV"), start=T, end=T)
            every = ops.alert_event_counts(object(), building_id=None, system_code=None, allowed_systems=None, start=T, end=T)
        finally:
            dc._alert_counts = original
        self.assertEqual(calls, ["HVAC", "CCTV", "CCTV", None])
        self.assertEqual((both["alerts_raised"], one["alerts_raised"], every["alerts_raised"]), (4, 2, 2))


class ChatSessionScopeTests(unittest.TestCase):
    def run_reads(self, shared, building, systems, fn):
        from unittest import mock
        from app.boxes.analytics.impl import chat_reads
        with mock.patch.object(chat_reads, "da", shared):
            session = ChatReadsImpl(mock.MagicMock(), building, systems)
            return session, fn(session)

    def test_every_read_runs_in_the_sessions_building_and_system_scope(self):
        shared = FakeShared(buildings={"B7": 7}, camera={"as_of": None, "offline": [], "online": 0, "unknown": []})
        session, _ = self.run_reads(shared, "B7", ("HVAC", "NETWORKING"), lambda s: (
            s.open_incidents(), s.open_incident_count(), s.camera_status(), s.metric_latest("temperature", "x"),
            s.alert_records(hours=24), s.alert_event_counts(24), s.crac_latest_temperature(), s.latest_high_temp_alert(1)))
        self.assertFalse(session.unknown_building)
        scoped = [kw for name, kw in shared.calls if name != "overview_window" and name != "building_id_for_code"]
        self.assertGreaterEqual(len(scoped), 8)
        for kw in scoped:
            self.assertEqual(kw["building_id"], 7, kw)
            self.assertEqual(tuple(kw["allowed_systems"]), ("HVAC", "NETWORKING"), kw)

    def test_an_unknown_building_reads_nothing_and_is_never_widened_to_all_buildings(self):
        shared = FakeShared(buildings={})
        session, out = self.run_reads(shared, "NOPE", None, lambda s: (
            s.open_incidents(), s.open_incident_count(), s.camera_status(), s.metric_latest("temperature", "x"),
            s.alert_records(hours=24), s.alert_event_counts(24), s.crac_latest_temperature(), s.latest_high_temp_alert(1),
            s.get_alert(5)))
        self.assertTrue(session.unknown_building)
        self.assertEqual(shared.names(), ["building_id_for_code"])        # nothing else was read
        self.assertEqual(out[0], [])
        self.assertEqual(out[1], 0)

    def test_alert_lookup_outside_the_scope_is_none_and_the_stored_alert_is_not_read(self):
        shared = FakeShared(records=(0, []))
        _, alert = self.run_reads(shared, None, ("CCTV",), lambda s: s.get_alert(5))
        self.assertIsNone(alert)
        self.assertNotIn("get_alert", shared.names())


class NoSecondImplementationTests(unittest.TestCase):
    """Requirement 8: where a shared service exists, Chat holds no calculation of that metric."""

    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_chat_has_no_sql_at_all(self):
        for rel in ("app/boxes/analytics/impl/chat_reads.py", "app/boxes/chat/impl/answers.py", "app/boxes/chat/impl/tool_router.py"):
            text = self.read(rel)
            self.assertIsNone(re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\b\s", text), rel)
            self.assertNotRegex(text, r"\bFROM\s+(alerts|incidents|event_records|telemetry_records|assets)\b", rel)

    def test_dashboard_and_chat_call_the_same_shared_functions(self):
        dash = self.read("app/boxes/db/impl/stored_reads.py")
        chat = self.read("app/boxes/analytics/impl/chat_reads.py")
        for name in ("open_incident_counts", "overview_window"):
            self.assertIn(f"operational_reads.{name}", dash)
            self.assertIn(f"da.{name}", chat)
        self.assertIn("ALERT_RECORD_WHERE", dash)                                 # the Alerts list filter ...
        self.assertIn("da.alert_record_page", chat)                              # ... is the one Chat counts and lists with
        self.assertIs(stored_reads.ALERT_SQL, ops.ALERT_SQL)

    def test_the_incident_scope_predicate_exists_once(self):
        sources = {rel: self.read(rel) for rel in ("app/boxes/db/impl/stored_reads.py", "app/boxes/db/impl/operational_reads.py")}
        needle = "ist.code=ANY(%(allowed_systems)s::text[])"
        self.assertEqual([rel for rel, text in sources.items() if needle in text], ["app/boxes/db/impl/operational_reads.py"])

    def test_camera_and_asset_status_share_the_fault_state_cte(self):
        self.assertIn("LATEST_FAULT_STATE_CTE", self.read("app/boxes/db/impl/dashboard_core.py"))
        self.assertIn("dc.LATEST_FAULT_STATE_CTE", self.read("app/boxes/db/impl/operational_reads.py"))
        self.assertEqual(self.read("app/boxes/db/impl/dashboard_core.py").count("latest_fault_state AS ("), 1)

    def test_readings_come_from_the_valid_view_the_dashboard_uses(self):
        shared = self.read("app/boxes/db/impl/operational_reads.py")
        self.assertNotRegex(shared, r"FROM\s+telemetry_records")
        self.assertGreaterEqual(shared.count("v_telemetry_valid"), 2)


if __name__ == "__main__":
    unittest.main()
