"""Overview KPIs "Open critical alerts" (alerts table) and "Critical events" (event_records, key ``critical_alerts``).

Needs a DISPOSABLE PostgreSQL with the repository schema + seed + migrations (see tests/integration/pg_guard.py). Fixture rows
are inserted after the seed's newest record and deleted again.

What is proven, against ground truth written as plain SQL (no dashboard code):
  * the two KPIs have independent definitions: alert records vs device events;
  * "Open critical alerts" counts severity critical and status open/acknowledged only, with no time window;
  * the value follows the database: changing alert records moves it and never moves Critical events, and changing events moves
    Critical events and never moves it;
  * the building / system / allowed-system scope narrows it exactly as it narrows the Alerts list.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import timedelta

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, os.path.dirname(__file__))
from pg_guard import disposable_pg_target  # noqa: E402

disposable_pg_target()

from app.boxes.db import api as da   # noqa: E402

OPEN, CRIT = "open_critical_alerts", "critical_alerts"


def _dsn():
    return dict(host=os.environ["PGHOST"], port=int(os.environ["PGPORT"]), dbname=os.environ["PGDATABASE"],
                user=os.environ["PGUSER"], password=os.environ["PGPASSWORD"])


class OpenCriticalAlertsKpiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(**_dsn(), row_factory=dict_row, autocommit=True)
        cls.alert_ids, cls.event_ids = [], []
        # the seed's buildings 1 (most assets) and 2 (CRAC, Control Room, Annex), by their stored codes
        cls.B1, cls.B2 = (cls._one("SELECT building_code FROM buildings WHERE building_id=%s", (i,))["building_code"] for i in (1, 2))
        cls.last = cls._one("SELECT max(ts) AS m FROM (SELECT ts FROM v_telemetry_valid UNION ALL "
                            "SELECT ts FROM event_records) x")["m"]
        cls.t0 = cls.last + timedelta(hours=1)
        try:
            cls._seed()
        except BaseException:
            cls.tearDownClass()                 # setUpClass failing skips tearDownClass: never leave fixture rows behind
            raise

    @classmethod
    def _seed(cls):
        # Records after the seed's newest data, so the Dashboard window anchor is unchanged: three active critical alerts
        # (B1 HVAC open, B1 NETWORKING acknowledged, B2 HVAC open), a CCTV one in B1, and rows that must never count.
        cls.alert("HVAC-AHU-01", "critical", "open", hours=2)
        cls.alert("NET-SW-01", "critical", "acknowledged", hours=3)
        cls.alert("HVAC-CRAC-01", "critical", "open", hours=5)
        cls.alert("CCTV-CAM-01", "critical", "open", hours=400, rule="CAMERA_OFFLINE")      # far outside any 24 h window
        cls.alert("HVAC-AHU-01", "critical", "resolved", hours=4)                           # resolved: not active
        cls.alert("HVAC-AHU-01", "warning", "open", hours=2)                                # not critical
        cls.alert("NET-SW-01", "info", "acknowledged", hours=3, rule="LINK_DOWN")           # not critical

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute("DELETE FROM alerts WHERE alert_id = ANY(%s)", (cls.alert_ids,))
        cls.conn.execute("DELETE FROM event_records WHERE event_id = ANY(%s)", (cls.event_ids,))
        cls.conn.close()

    @classmethod
    def _one(cls, sql, params=()):
        return cls.conn.execute(sql, params).fetchone()

    @classmethod
    def alert(cls, code, severity, status, *, hours, rule="HVAC_HIGH_TEMP"):
        # (rule, asset, first_ts) is unique: every fixture gets its own second
        first = cls.t0 - timedelta(hours=hours, seconds=len(cls.alert_ids) + 1)
        resolved = first + timedelta(minutes=5) if status == "resolved" else None
        row = cls._one("""INSERT INTO alerts (rule_id, detection_method, severity, asset_id, title, summary, first_ts, last_ts,
                          detected_ts, evidence, status, resolved_ts)
                          SELECT %s,'threshold',%s,asset_id,%s,'fixture',%s,%s,%s,'{}'::jsonb,%s,%s FROM assets WHERE asset_code=%s
                          RETURNING alert_id""",
                       (rule, severity, f"fixture {severity} {code}", first, first + timedelta(minutes=5),
                        first + timedelta(minutes=6), status, resolved, code))
        cls.alert_ids.append(row["alert_id"])
        return row["alert_id"]

    def event(self, code, name, severity):
        """A critical device event INSIDE the current window (it does not move the window anchor); removed after the test."""
        row = self._one("""INSERT INTO event_records (asset_id, event_type_id, ts, severity)
                           SELECT asset_id,(SELECT event_type_id FROM event_types WHERE name=%s),%s,%s FROM assets
                           WHERE asset_code=%s RETURNING event_id""", (name, self.last - timedelta(minutes=1), severity, code))
        self.addCleanup(lambda: self.conn.execute("DELETE FROM event_records WHERE event_id=%s", (row["event_id"],)))

    def set_status(self, alert_id, status):
        self.conn.execute("UPDATE alerts SET status=%s, resolved_ts = CASE WHEN %s='resolved' THEN now() ELSE NULL END "
                          "WHERE alert_id=%s", (status, status, alert_id))

    def cards(self, system=None, building=None, allowed=None, hours=24):
        over = da.get_dashboard_overview(hours, system, building, allowed_systems=allowed)
        by_key = {c["key"]: c for c in over["kpis"]}
        return by_key[OPEN], by_key[CRIT]

    def oracle_open_critical(self, building_id=None, systems=None):
        """Plain independent SQL: critical alert records that are open or acknowledged, in the building / systems."""
        return self._one("""SELECT count(*) AS n FROM alerts al JOIN assets a USING (asset_id)
                            JOIN system_types st USING (system_type_id) JOIN locations l USING (location_id)
                            WHERE al.severity='critical' AND al.status IN ('open','acknowledged')
                              AND (%s::bigint IS NULL OR l.building_id=%s::bigint)
                              AND (%s::text[] IS NULL OR st.code = ANY(%s::text[]))""",
                         (building_id, building_id, systems, systems))["n"]

    # ------------------------------------------------------------------ definitions
    def test_the_card_is_the_alert_record_count_and_critical_events_keeps_its_own_label(self):
        open_card, events_card = self.cards()
        self.assertEqual(open_card["label"], "Open critical alerts")
        self.assertEqual(open_card["unit"], "alerts")
        self.assertEqual(events_card["label"], "Critical events")      # renamed; key and meaning unchanged
        self.assertEqual(open_card["value"], self.oracle_open_critical())
        self.assertGreaterEqual(open_card["value"], 4)                 # the 4 active critical fixtures (+ any in the seed)

    def test_resolved_warning_and_info_alerts_are_never_counted(self):
        before = self.oracle_open_critical()
        self.assertEqual(self.cards()[0]["value"], before)
        extra = [self.alert("HVAC-AHU-01", "critical", "resolved", hours=1), self.alert("HVAC-AHU-01", "warning", "open", hours=1),
                 self.alert("HVAC-AHU-01", "info", "acknowledged", hours=1, rule="LINK_DOWN")]
        self.assertEqual(self.cards()[0]["value"], before)
        self.assertEqual(self.oracle_open_critical(), before)
        self.assertEqual(len(extra), 3)

    def test_it_has_no_time_window_and_the_selected_window_does_not_change_it(self):
        values = {self.cards(hours=h)[0]["value"] for h in (1, 24, 168)}
        self.assertEqual(values, {self.oracle_open_critical()})        # includes the 400 h old active CCTV alert

    # ------------------------------------------------------------------ dynamic
    def test_changing_alert_records_moves_the_new_kpi_and_never_critical_events(self):
        base_open, base_events = (c["value"] for c in self.cards())
        new = self.alert("HVAC-AHU-01", "critical", "open", hours=1)                    # a new active critical alert
        open_card, events_card = self.cards()
        self.assertEqual((open_card["value"], events_card["value"]), (base_open + 1, base_events))
        self.set_status(new, "acknowledged")                                            # acknowledged still counts
        self.assertEqual(self.cards()[0]["value"], base_open + 1)
        self.set_status(new, "resolved")                                                # resolved leaves the KPI
        open_card, events_card = self.cards()
        self.assertEqual((open_card["value"], events_card["value"]), (base_open, base_events))
        self.set_status(new, "open")                                                    # reopened comes back
        self.assertEqual(self.cards()[0]["value"], base_open + 1)
        self.conn.execute("UPDATE alerts SET severity='warning' WHERE alert_id=%s", (new,))   # no longer critical
        open_card, events_card = self.cards()
        self.assertEqual((open_card["value"], events_card["value"]), (base_open, base_events))
        self.assertEqual(open_card["value"], self.oracle_open_critical())

    def test_changing_events_moves_critical_events_and_never_the_new_kpi(self):
        base_open, base_events = (c["value"] for c in self.cards())
        self.event("HVAC-AHU-01", "hvac_fault", "critical")
        open_card, events_card = self.cards()
        self.assertEqual((open_card["value"], events_card["value"]), (base_open, base_events + 1))
        self.assertEqual(self.cards(hours=168)[0]["value"], base_open)

    # ------------------------------------------------------------------ scope
    def test_building_and_system_filters_narrow_it_like_the_alerts_list(self):
        scopes = [(None, None, None, None), (self.B1, None, 1, None), (self.B2, None, 2, None), (None, "HVAC", None, ["HVAC"]),
                  (self.B1, "HVAC", 1, ["HVAC"]), (self.B1, "NETWORKING", 1, ["NETWORKING"]), (self.B2, "CCTV", 2, ["CCTV"]),
                  (self.B1, "CCTV", 1, ["CCTV"])]
        for building, system, building_id, systems in scopes:
            with self.subTest(building=building, system=system):
                value = self.cards(system, building)[0]["value"]
                self.assertEqual(value, self.oracle_open_critical(building_id, systems))
                page = da.get_alert_page(1, 0, "critical", system, None, building)      # the Alerts list, unfiltered by status
                self.assertIsNotNone(page)
                self.assertLessEqual(value, page[0])                                    # the list also shows resolved ones
        self.assertGreater(self.cards(None, self.B1)[0]["value"], self.cards(None, self.B2)[0]["value"])

    def test_allowed_systems_scope_never_widens_the_count(self):
        everything = self.cards(None, self.B1)[0]["value"]
        for allowed in (("HVAC",), ("NETWORKING",), ("HVAC", "NETWORKING"), ("ACCESS_CONTROL",)):
            with self.subTest(allowed=allowed):
                value = self.cards(None, self.B1, allowed)[0]["value"]
                self.assertEqual(value, self.oracle_open_critical(1, list(allowed)))
                self.assertLessEqual(value, everything)
        # a system selected inside the caller's scope is counted; the caller's other systems are not added
        self.assertEqual(self.cards("HVAC", self.B1, ("HVAC", "NETWORKING"))[0]["value"], self.oracle_open_critical(1, ["HVAC"]))

    def test_critical_events_is_unchanged_by_the_allowed_systems_it_never_read(self):
        # the event KPI keeps its own definition (event_records, window): the alert fixtures above are not in it
        _, events = self.cards(None, self.B1)
        oracle = self._one("""SELECT count(*) AS n FROM event_records er JOIN assets a USING (asset_id)
                              JOIN locations l USING (location_id)
                              WHERE er.severity='critical' AND l.building_id=1 AND er.ts >= %s AND er.ts < %s""",
                           (self.last - timedelta(hours=24), self.last + timedelta(seconds=1)))["n"]
        self.assertEqual(events["value"], oracle)


if __name__ == "__main__":
    unittest.main()
