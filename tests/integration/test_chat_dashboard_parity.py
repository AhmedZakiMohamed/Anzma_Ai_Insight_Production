"""Step 3 parity proof: Chat, the Dashboard and the Alerts API return the same facts for the same scope and window.

Needs a DISPOSABLE PostgreSQL with the repository schema + seed + migrations (PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE,
PGPORT in 18000-19999, see tests/integration/pg_guard.py). It inserts deterministic fixture rows (alerts, incidents, camera
events, readings) after the seed's newest record and deletes them again; the seed is not modified.

Each test compares two independent callers of the SAME definition: the Dashboard overview (``get_dashboard_overview``) or the
Alerts list (``get_alert_page``) against Chat's session (``ChatReadsImpl``) and, for the end-to-end cases, the real Chat box
(``answer``) over a real Analytics box. Ground truth is also written down by hand from the fixtures, so "both callers
share the same bug" cannot pass.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, os.path.dirname(__file__))
from pg_guard import disposable_pg_target  # noqa: E402

disposable_pg_target()          # refuse to run against anything but a disposable database

from app.boxes.analytics.api import analytics_box                       # noqa: E402
from app.boxes.analytics.impl.chat_reads import ChatReadsImpl           # noqa: E402
from app.boxes.chat.api import ChatIn, chat_box                         # noqa: E402
from app.boxes.config.api import config_box                             # noqa: E402
from app.boxes.db import api as da                                      # noqa: E402
from app.boxes.db.impl import dashboard_core                            # noqa: E402
from app.boxes.db.impl.provider import PgDatabase                       # noqa: E402

HOURS = (24, 48, 168)


def chat_clock(at):
    """Chat's time window ends at the CURRENT time (owner decision 2026-12-23), the Dashboard's at the newest stored record.
    Setting Chat's clock to that record's instant compares both over the same records."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz or timezone.utc)
    return mock.patch("app.boxes.analytics.impl.chat_reads.datetime", Clock)


def _dsn():
    return dict(host=os.environ["PGHOST"], port=int(os.environ["PGPORT"]), dbname=os.environ["PGDATABASE"],
                user=os.environ["PGUSER"], password=os.environ["PGPASSWORD"])


# seed buildings 1 (most assets) and 2 (CRAC, Control Room, Annex); their codes differ per database, so read them (guarded above)
with psycopg.connect(**_dsn()) as _c:
    B1, B2 = (_c.execute("SELECT building_code FROM buildings WHERE building_id = %s", (i,)).fetchone()[0] for i in (1, 2))


class ParityBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(**_dsn(), row_factory=dict_row, autocommit=True)
        cls.db = PgDatabase(config_box().db())
        cls.ids = {"alerts": [], "incidents": [], "events": [], "telemetry": []}
        cls._seed_fixtures()

    @classmethod
    def tearDownClass(cls):
        c = cls.conn
        c.execute("DELETE FROM alerts WHERE alert_id = ANY(%s)", (cls.ids["alerts"],))
        c.execute("DELETE FROM incidents WHERE incident_id = ANY(%s)", (cls.ids["incidents"],))
        c.execute("DELETE FROM event_records WHERE event_id = ANY(%s)", (cls.ids["events"],))
        c.execute("DELETE FROM telemetry_records WHERE telemetry_id = ANY(%s)", (cls.ids["telemetry"],))
        c.close()

    # ------------------------------------------------------------------ fixtures
    @classmethod
    def _one(cls, sql, params=()):
        return cls.conn.execute(sql, params).fetchone()

    @classmethod
    def _asset(cls, code):
        return cls._one("SELECT asset_id, location_id FROM assets WHERE asset_code=%s", (code,))

    @classmethod
    def _alert(cls, code, severity, status, first, incident=None, rule="HVAC_HIGH_TEMP"):
        asset = cls._asset(code)["asset_id"]
        resolved = first + timedelta(minutes=5) if status == "resolved" else None
        row = cls._one("""INSERT INTO alerts (rule_id, detection_method, severity, asset_id, title, summary, first_ts, last_ts,
                          detected_ts, evidence, status, resolved_ts, incident_id)
                          VALUES (%s,'threshold',%s,%s,%s,'fixture',%s,%s,%s,'{}'::jsonb,%s,%s,%s) RETURNING alert_id""",
                       (rule, severity, asset, f"fixture {severity} {code}", first, first + timedelta(minutes=5),
                        first + timedelta(minutes=6), status, resolved, incident))
        cls.ids["alerts"].append(row["alert_id"])
        return row["alert_id"]

    @classmethod
    def _incident(cls, code, severity, status):
        loc = cls._asset(code)["location_id"]
        row = cls._one("""INSERT INTO incidents (location_id, title, severity, status, first_ts, last_ts, resolved_ts)
                          VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING incident_id""",
                       (loc, f"fixture incident {code}", severity, status, cls.t0 - timedelta(hours=3),
                        cls.t0 - timedelta(hours=2), cls.t0 if status == "resolved" else None))
        cls.ids["incidents"].append(row["incident_id"])
        return row["incident_id"]

    @classmethod
    def _event(cls, code, event, ts, severity="warning"):
        row = cls._one("""INSERT INTO event_records (asset_id, event_type_id, ts, severity)
                          VALUES (%s,(SELECT event_type_id FROM event_types WHERE name=%s),%s,%s) RETURNING event_id""",
                       (cls._asset(code)["asset_id"], event, ts, severity))
        cls.ids["events"].append(row["event_id"])

    def fixture_event(self, code, event, ts, severity="warning"):
        """An event that exists for ONE test only."""
        before = len(self.ids["events"])
        self._event(code, event, ts, severity)
        new = self.ids["events"][before:]
        del self.ids["events"][before:]
        self.addCleanup(lambda: self.conn.execute("DELETE FROM event_records WHERE event_id = ANY(%s)", (new,)))

    def oracle_event_counts(self, building_id, hours):
        """Alert-event KPIs by a plain independent query (no dashboard code): severity warning/critical in the window."""
        last = self.conn_last()
        row = self.conn.execute("""SELECT count(*) FILTER (WHERE er.severity IN ('warning','critical')) AS raised,
                   count(*) FILTER (WHERE er.severity = 'critical') AS critical
            FROM event_records er JOIN assets a USING (asset_id) JOIN locations l USING (location_id)
            WHERE er.ts >= %s AND er.ts < %s AND (%s::bigint IS NULL OR l.building_id = %s::bigint)""",
                                (last - timedelta(hours=hours), last + timedelta(seconds=1), building_id, building_id)).fetchone()
        return row["raised"], row["critical"]

    @classmethod
    def _reading(cls, code, metric, ts, value, quality=None):
        row = cls._one("""INSERT INTO telemetry_records (asset_id, metric_id, ts, value, quality)
                          VALUES (%s,(SELECT metric_id FROM metric_types WHERE name=%s),%s,%s,%s) RETURNING telemetry_id""",
                       (cls._asset(code)["asset_id"], metric, ts, value, quality))
        cls.ids["telemetry"].append(row["telemetry_id"])

    @classmethod
    def _seed_fixtures(cls):
        last = cls._one("SELECT max(ts) AS m FROM (SELECT ts FROM v_telemetry_valid UNION ALL SELECT ts FROM event_records) x")["m"]
        cls.t0 = last + timedelta(hours=1)                       # every fixture row is newer than the seed
        t0 = cls.t0
        # Alert RECORDS (the alerts table). 5 inside the 24 h window ending at t0, 1 at 36 h, 1 at 100 h.
        a = cls._alert
        i_crit_b1 = cls._incident("HVAC-AHU-01", "critical", "open")        # building 1, HVAC only
        i_warn_b1 = cls._incident("NET-SW-01", "warning", "acknowledged")   # building 1, NETWORKING only
        i_done_b1 = cls._incident("ACS-RDR-01", "warning", "resolved")      # resolved: never counted as open
        i_warn_b2 = cls._incident("HVAC-CRAC-01", "warning", "open")        # building 2, HVAC only
        i_mixed_b1 = cls._incident("HVAC-CHL-01", "critical", "open")       # building 1, HVAC + CCTV alerts (mixed systems)
        a("HVAC-AHU-01", "critical", "open", t0 - timedelta(hours=2), i_crit_b1)
        a("NET-SW-01", "warning", "acknowledged", t0 - timedelta(hours=3), i_warn_b1)
        a("ACS-RDR-01", "warning", "resolved", t0 - timedelta(hours=4), i_done_b1, "ACCESS_FORCED")
        a("HVAC-CRAC-01", "warning", "open", t0 - timedelta(hours=5), i_warn_b2)
        a("HVAC-CHL-01", "critical", "open", t0 - timedelta(hours=6), i_mixed_b1)
        a("CCTV-CAM-01", "info", "open", t0 - timedelta(hours=6, minutes=30), i_mixed_b1, "CAMERA_OFFLINE")
        a("NET-AP-01", "info", "open", t0 - timedelta(hours=36), None, "LINK_DOWN")
        a("HVAC-CRAC-01", "critical", "resolved", t0 - timedelta(hours=100), None)
        # Alert EVENTS (the Dashboard KPIs): deliberately NOT equal to the alert records above.
        cls._event("NET-SW-02", "link_down", t0 - timedelta(hours=1), "critical")
        cls._event("NET-SW-02", "link_up", t0 - timedelta(minutes=30), "info")
        cls._event("HVAC-CRAC-01", "hvac_fault", t0 - timedelta(hours=7), "warning")
        cls._event("NET-SW-01", "link_down", t0 - timedelta(hours=40), "critical")      # outside 24 h, inside 48 h
        # Readings: a good newest CRAC temperature, and a newer BAD-quality one that must be ignored everywhere.
        cls._reading("HVAC-CRAC-01", "temperature", t0, 33.25)
        cls._reading("HVAC-CRAC-01", "temperature", t0 + timedelta(minutes=1), 99.0, "BAD")

    # ------------------------------------------------------------------ helpers
    def reads(self, building_code=None, allowed_systems=None):
        """One real Chat read session (one cursor of the operational connection)."""
        conn = self.db.connection()
        self.addCleanup(conn.close)
        return ChatReadsImpl(conn.cursor(), building_code, allowed_systems)

    def overview(self, hours, system=None, building=None, allowed=None):
        return da.get_dashboard_overview(hours, system, building, allowed_systems=allowed)

    @staticmethod
    def card(overview, key):
        return next(card for card in overview["kpis"] if card["key"] == key)


# -------------------------------------------------------------------------------------------------------- alerts
class AlertMetricParityTests(ParityBase):
    SCOPES = [dict(building=None, system=None), dict(building=B1, system=None), dict(building=B2, system=None),
              dict(building=None, system="HVAC"), dict(building=B1, system="HVAC"), dict(building=B1, system="NETWORKING"),
              dict(building=B2, system="CCTV")]

    def setUp(self):
        clock = chat_clock(self.conn_last() + timedelta(seconds=1))
        clock.start()
        self.addCleanup(clock.stop)

    def test_chat_event_counts_equal_the_dashboard_tiles_for_every_scope_and_window(self):
        for scope in self.SCOPES:
            for hours in HOURS:
                over = self.overview(hours, scope["system"], scope["building"])
                chat = self.reads(scope["building"]).alert_event_counts(hours, scope["system"])
                with self.subTest(scope=scope, hours=hours):
                    self.assertEqual(chat["alerts_raised"], self.card(over, "alerts_raised")["value"])
                    self.assertEqual(chat["critical_alerts"], self.card(over, "critical_alerts")["value"])
                    # Chat's window ends at its current time and has exactly the asked length
                    self.assertEqual(chat["end"], self.conn_last() + timedelta(seconds=1))
                    self.assertEqual(chat["start"], chat["end"] - timedelta(hours=hours))

    def test_allowed_systems_scope_equals_the_dashboard_system_filter(self):
        for system in ("HVAC", "NETWORKING"):
            over = self.overview(48, system, B1)
            chat = self.reads(B1, [system]).alert_event_counts(48)
            self.assertEqual(chat["critical_alerts"], self.card(over, "critical_alerts")["value"], system)
        two = self.reads(B1, ["HVAC", "NETWORKING"]).alert_event_counts(48)
        one = [self.reads(B1, [s]).alert_event_counts(48) for s in ("HVAC", "NETWORKING")]
        self.assertEqual(two["alerts_raised"], sum(o["alerts_raised"] for o in one))      # summed, never widened

    def test_event_counts_match_an_independent_query_and_the_fixture_events(self):
        for building, building_id in ((None, None), (B1, 1), (B2, 2)):
            for hours in HOURS:
                chat = self.reads(building).alert_event_counts(hours)
                self.assertEqual((chat["alerts_raised"], chat["critical_alerts"]), self.oracle_event_counts(building_id, hours),
                                 (building, hours))
        # the 40 h-old critical fixture event is inside the 48 h window and outside the 24 h one (building 1)
        self.assertGreaterEqual(self.reads(B1).alert_event_counts(48)["critical_alerts"]
                                - self.reads(B1).alert_event_counts(24)["critical_alerts"], 1)

    def test_alert_records_are_a_different_metric_from_the_event_kpis(self):
        records, _, _ = self.reads(B1).alert_records(severity="critical", hours=24)
        events = self.reads(B1).alert_event_counts(24)["critical_alerts"]
        self.assertEqual(records, 2)             # two critical alert RECORDS in building 1 (AHU-01 and CHL-01): fixtures only
        self.assertEqual(events, self.oracle_event_counts(1, 24)[1])
        self.assertNotEqual(records, events)     # the two definitions are not interchangeable, and Chat keeps them apart

    def test_alert_records_equal_the_alerts_api_list_total(self):
        cases = [dict(severity=None, status=None, system=None, building=None),
                 dict(severity="critical", status=None, system=None, building=B1),
                 dict(severity=None, status="open", system="HVAC", building=None),
                 dict(severity="warning", status="acknowledged", system="NETWORKING", building=B1),
                 dict(severity=None, status="resolved", system=None, building=B2)]
        for case in cases:
            total, _ = da.get_alert_page(10, 0, case["severity"], case["system"], case["status"], case["building"])
            chat_total, _, _ = self.reads(case["building"]).alert_records(
                severity=case["severity"], statuses=[case["status"]] if case["status"] else None,
                system_code=case["system"])
            self.assertEqual(chat_total, total, case)

    def test_open_alert_records_mean_open_or_acknowledged(self):
        open_n, rows, _ = self.reads(B1).alert_records(statuses=["open", "acknowledged"], limit=50)
        resolved, _, _ = self.reads(B1).alert_records(statuses=["resolved"])
        self.assertTrue(all(r["status"] in ("open", "acknowledged") for r in rows))
        total, _, _ = self.reads(B1).alert_records()
        self.assertEqual(open_n + resolved, total)

    def test_record_window_counts_back_from_the_current_time_not_the_latest_record(self):
        inside, rows, window = self.reads(B1).alert_records(hours=24, limit=50)
        self.assertEqual(inside, 5)                                    # the 36 h and 100 h records are outside the window
        self.assertTrue(all(window[0] <= r["first_ts"] < window[1] for r in rows))
        wide, _, _ = self.reads(B1).alert_records(hours=48)
        self.assertEqual(wide, 6)
        with chat_clock(self.conn_last() + timedelta(days=10)):        # no new data for ten days: "last 24 hours" holds nothing
            later, _, window = self.reads(B1).alert_records(hours=24)
        self.assertEqual((later, window[1]), (0, self.conn_last() + timedelta(days=10)))

    def test_listing_returns_real_records_with_details(self):
        total, rows, _ = self.reads(B1).alert_records(severity="critical", limit=5)
        self.assertEqual(total, len(rows))
        self.assertEqual({r["asset_name"] for r in rows}, {"Air Handler 1", "Chiller 1"})
        for row in rows:
            self.assertTrue(row["title"] and row["zone"] and row["system"] == "HVAC" and row["first_ts"])

    def conn_last(self):
        row = self.conn.execute("SELECT max(ts) AS m FROM (SELECT ts FROM v_telemetry_valid UNION ALL "
                                "SELECT ts FROM event_records) x").fetchone()
        return row["m"]

    def test_end_to_end_answers_carry_the_dashboard_numbers(self):
        box = chat_box(None, analytics_box(self.db), identity=None, use_llm_default=False)
        for building in (None, B1, B2):
            over = self.overview(24, None, building)
            critical = box.answer(ChatIn(message="How many critical alerts are there?", hours=24, building_code=building,
                                         use_llm=False))
            raised = box.answer(ChatIn(message="How many alerts were raised?", hours=24, building_code=building,
                                       use_llm=False))
            self.assertEqual(critical["count"], self.card(over, "critical_alerts")["value"], building)
            self.assertEqual(raised["count"], self.card(over, "alerts_raised")["value"], building)
            self.assertEqual((critical["metric"], raised["metric"]), ("critical_alerts", "alerts_raised"))
        listing = box.answer(ChatIn(message="Show me the critical alerts", building_code=B1, use_llm=False))
        self.assertTrue(listing["answer"].startswith("Alert records, newest first"))
        self.assertEqual(len(listing["sources"]), 2)


# ------------------------------------------------------------------------------------------------------ incidents
class IncidentParityTests(ParityBase):
    def test_chat_open_incident_count_equals_the_dashboard_tile_for_identical_scopes(self):
        scopes = [(None, None), (B1, None), (B2, None), (None, ("HVAC",)), (B1, ("HVAC",)), (B1, ("NETWORKING",)),
                  (B1, ("HVAC", "NETWORKING")), (B2, ("HVAC",)), (B1, ("ACCESS_CONTROL",)), (B1, ("CCTV",))]
        for building, allowed in scopes:
            over = self.overview(24, None, building, allowed)
            chat = self.reads(building, allowed)
            with self.subTest(building=building, allowed=allowed):
                self.assertEqual(chat.open_incident_count(), self.card(over, "open_incidents")["value"])
                rows = chat.open_incidents()
                if chat.open_incident_count() <= 6:
                    self.assertEqual(len(rows), chat.open_incident_count())

    def test_same_status_definition_open_means_not_resolved(self):
        titles = {r["title"] for r in self.reads(B1).open_incidents()}
        self.assertIn("fixture incident NET-SW-01", titles)            # acknowledged counts as open
        self.assertNotIn("fixture incident ACS-RDR-01", titles)        # resolved does not

    def test_hand_computed_fixture_values_per_scope(self):
        def fixture_titles(building, allowed):
            return sorted(r["title"].replace("fixture incident ", "") for r in self.reads(building, allowed).open_incidents()
                          if r["title"].startswith("fixture incident"))
        self.assertEqual(fixture_titles(B1, None), ["HVAC-AHU-01", "HVAC-CHL-01", "NET-SW-01"])
        self.assertEqual(fixture_titles(B2, None), ["HVAC-CRAC-01"])
        self.assertEqual(fixture_titles(B1, ("HVAC",)), ["HVAC-AHU-01"])      # the mixed HVAC+CCTV incident is withheld
        self.assertEqual(fixture_titles(B1, ("HVAC", "CCTV")), ["HVAC-AHU-01", "HVAC-CHL-01"])
        self.assertEqual(fixture_titles(B1, ("NETWORKING",)), ["NET-SW-01"])
        self.assertEqual(fixture_titles(B1, ("ACCESS_CONTROL",)), [])           # its only incident is resolved

    def test_a_restricted_scope_never_returns_an_incident_outside_it(self):
        everything = {r["incident_id"]: r for r in self.reads(None).open_incidents()}
        scopes = [(B1, ("HVAC",)), (B2, ("HVAC",)), (B1, ("NETWORKING",)), (B1, ("CCTV",)), (B2, ("NETWORKING",))]
        for building, allowed in scopes:
            for row in self.reads(building, allowed).open_incidents():
                alert_systems = {r["system"] for r in self.conn.execute(
                    "SELECT st.code AS system FROM alerts al JOIN assets a USING (asset_id) "
                    "JOIN system_types st USING (system_type_id) WHERE al.incident_id=%s", (row["incident_id"],))}
                locs = {r["building_id"] for r in self.conn.execute(
                    "SELECT l.building_id FROM incidents i JOIN locations l USING (location_id) WHERE i.incident_id=%s",
                    (row["incident_id"],))}
                with self.subTest(building=building, allowed=allowed, incident=row["incident_id"]):
                    self.assertTrue(alert_systems <= set(allowed))
                    self.assertEqual(locs, {1 if building == B1 else 2})
                    self.assertIn(row["incident_id"], everything)

    def test_incident_alert_ids_are_listed_and_unknown_building_returns_nothing(self):
        row = next(r for r in self.reads(B1).open_incidents() if r["title"].endswith("HVAC-CHL-01"))
        self.assertEqual(len(row["alert_ids"]), 2)
        ghost = self.reads("NO-SUCH-BUILDING")
        self.assertTrue(ghost.unknown_building)
        self.assertEqual((ghost.open_incidents(), ghost.open_incident_count()), ([], 0))
        self.assertEqual(ghost.alert_records()[0], 0)

    def test_end_to_end_answer_count_equals_the_dashboard_value(self):
        box = chat_box(None, analytics_box(self.db), identity=None, use_llm_default=False)
        for building in (None, B1, B2):
            out = box.answer(ChatIn(message="Are there any open incidents?", building_code=building, use_llm=False))
            self.assertEqual(out["count"], self.card(self.overview(24, None, building), "open_incidents")["value"], building)


# -------------------------------------------------------------------- cameras, temperature, humidity
class CameraAndReadingParityTests(ParityBase):
    def test_camera_state_follows_the_dashboard_fault_rule(self):
        # seed: Lobby Camera (building 1) has no status event -> unknown; Control Room Camera (building 2) offline
        b1 = self.reads(B1).camera_status()
        self.assertEqual((b1["as_of"], b1["offline"], b1["unknown"]), (None, [], ["Lobby Camera"]))
        b2 = self.reads(B2).camera_status()
        self.assertEqual([r["asset_name"] for r in b2["offline"]], ["Control Room Camera"])
        # Lobby Camera goes offline; Control Room Camera gets offline+online at the SAME ts: the higher event_id (online) wins
        self.fixture_event("CCTV-CAM-01", "camera_offline", self.t0 - timedelta(minutes=10))
        self.fixture_event("CCTV-CAM-02", "camera_offline", self.t0 - timedelta(minutes=5))
        self.fixture_event("CCTV-CAM-02", "camera_online", self.t0 - timedelta(minutes=5), "info")
        every = self.reads(None).camera_status()
        self.assertEqual([r["asset_name"] for r in every["offline"]], ["Lobby Camera"])
        self.assertEqual((every["online"], every["unknown"]), (1, []))
        start, end, _ = da.overview_window(self.conn, 24)
        status = {r["asset_id"]: r["status"] for r in dashboard_core.asset_status_rows(self.conn, start, end)}
        lobby, control = self._asset("CCTV-CAM-01")["asset_id"], self._asset("CCTV-CAM-02")["asset_id"]
        self.assertIn(status[lobby], ("warning", "critical"))              # the dashboard shows the same camera as unhealthy
        self.assertNotIn(status[control], ("warning", "critical"))         # and the tie-broken online camera as not faulty

    def test_camera_scope_and_permissions(self):
        self.fixture_event("CCTV-CAM-01", "camera_offline", self.t0 - timedelta(minutes=10))
        self.assertEqual([r["asset_name"] for r in self.reads(B1, ["CCTV"]).camera_status()["offline"]], ["Lobby Camera"])
        self.assertEqual([r["asset_name"] for r in self.reads(B2, ["CCTV"]).camera_status()["offline"]],
                         ["Control Room Camera"])                          # each building sees only its own camera
        restricted = self.reads(B1, ["HVAC"])
        self.assertFalse(restricted.system_allowed("CCTV"))
        status = restricted.camera_status()
        self.assertEqual((status["offline"], status["unknown"], status["online"]), ([], [], 0))   # nothing outside the scope

    def test_latest_temperature_ignores_bad_quality_like_the_dashboard(self):
        row, status = self.reads(B2).metric_latest("temperature", "crac unit 1")
        self.assertEqual((status, float(row["value"])), ("ok", 33.25))     # not the newer BAD 99.0 reading
        self.assertEqual(row["asset_name"], "CRAC Unit 1")
        # the Dashboard KPI over a window holding exactly that reading is that value (same source view, same scope)
        summary = dashboard_core.get_dashboard_summary(
            self.conn, system_type="HVAC", building_id=2, start_time=dashboard_core.format_ts(row["ts"]),
            end_time=dashboard_core.format_ts(row["ts"] + timedelta(seconds=1)))
        self.assertEqual(summary["kpis"]["avg_zone_temp"]["value"], 33.25)

    def test_readings_respect_building_and_system_scope(self):
        self.assertEqual(self.reads(B1).metric_latest("temperature", "crac unit 1")[1], "no_data")     # CRAC is in building 2
        self.assertEqual(self.reads(B2, ["CCTV"]).metric_latest("temperature", "crac unit 1")[1], "no_data")
        self.assertEqual(self.reads(B2, ["HVAC"]).metric_latest("temperature", "crac unit 1")[1], "ok")
        self.assertEqual(self.reads(B2).metric_latest("temperature", "")[1], "no_target")
        self.assertEqual(self.reads("NO-SUCH").metric_latest("temperature", "crac unit 1")[1], "no_data")

    def test_zone_and_asset_targets_and_humidity_use_the_same_valid_readings(self):
        def oracle(metric, where):
            return self.conn.execute(f"""SELECT t.ts, t.value, a.name FROM v_telemetry_valid t JOIN metric_types m USING (metric_id)
                JOIN assets a USING (asset_id) JOIN locations l USING (location_id)
                WHERE m.name=%s AND {where} ORDER BY t.ts DESC, t.telemetry_id DESC LIMIT 1""", (metric,)).fetchone()
        for metric, target, where in (("humidity", "air handler 1", "a.name='Air Handler 1'"),
                                      ("humidity", "roof plant", "l.name='Roof Plant'"),
                                      ("temperature", "roof plant", "l.name='Roof Plant'")):
            row, status = self.reads(B1).metric_latest(metric, target)
            expected = oracle(metric, where)
            with self.subTest(metric=metric, target=target):
                self.assertEqual(status, "ok")
                self.assertEqual((row["ts"], float(row["value"]), row["asset_name"]),
                                 (expected["ts"], float(expected["value"]), expected["name"]))
        # "server room" names a zone: the "Server Room Reader" asset must not hijack it, and no zone reading is invented
        self.assertEqual(self.reads(B1).metric_latest("temperature", "server room")[1], "no_data")

    def test_crac_temperature_and_its_alert_use_the_shared_reads(self):
        crac = self.reads(None).crac_latest_temperature()
        self.assertEqual((crac[0]["asset_name"], float(crac[0]["value"])), ("CRAC Unit 1", 33.25))
        self.assertEqual(self.reads(B1).crac_latest_temperature(), [])           # outside the building scope
        alert = self.reads(B2).latest_high_temp_alert(crac[0]["asset_id"])
        self.assertEqual(alert[0]["severity"], "warning")                        # newest by first_ts (t0-5h), not the t0-100h one
        self.assertEqual(self.reads(B1).latest_high_temp_alert(crac[0]["asset_id"]), [])

    def test_alert_lookup_by_id_is_scope_checked(self):
        alert_id = self.ids["alerts"][3]                                         # the building-2 CRAC alert
        self.assertIsNotNone(self.reads(B2).get_alert(alert_id))
        self.assertIsNone(self.reads(B1).get_alert(alert_id))                    # a client-supplied id outside the building
        self.assertIsNone(self.reads(B2, ["CCTV"]).get_alert(alert_id))          # or outside the systems



if __name__ == "__main__":
    unittest.main()
