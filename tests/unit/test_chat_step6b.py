"""Mini-step 6b (G-25, G-30, G-31, G-33, G-34, G-36, G-37): chat answers say what they count, as of when, how much
is shown, and use plain words. No database: the DB box's shared reads are a scripted fake (tests/fakes/shared_reads.py)."""
import inspect
import re
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import chat_lite
from app.boxes.analytics.api import analytics_box
from app.boxes.analytics.impl import chat_reads
from app.boxes.chat.api import chat_box
from app.boxes.chat.impl import answers
from app.boxes.alerts.impl import alert_config
from tests.fakes.shared_reads import FakeShared

SNAKE = r"[A-Za-z]+_[A-Za-z_]+|\bTrue\b|\bFalse\b"


def _post(message, script=None, **body):
    """Returns (response body, the FakeShared: its ``calls`` say what was read and in which scope)."""
    shared = FakeShared(**(script or {}))
    app = FastAPI()
    app.include_router(chat_lite.create_router(chat_box(None, analytics_box(mock.MagicMock()), identity=None, use_llm_default=False)))
    with mock.patch.object(chat_reads, "da", shared):
        body = TestClient(app).post("/chat", json={"message": message, "use_llm": False, **body}).json()
    return body, shared


class AlertCountLabelTests(unittest.TestCase):  # G-33, step 3
    COUNT = {"records": (3, [])}
    NOTE_EN = ("This counts stored alert records; the dashboard's \"Alerts raised\" and \"Critical events\" tiles "
               "count events.")

    def test_counts_say_alert_records_and_how_they_differ_from_the_dashboard(self):
        body, _ = _post("How many open alerts are there?", self.COUNT)
        self.assertEqual(body["answer"], f"There are 3 open alert records in the database (all time). {self.NOTE_EN}")
        self.assertEqual(body["sources"][0]["text"], "Alert records (open, all time) — 3 matches; "
                                                     "not the dashboard's event-based alert tiles")
        body, _ = _post("How many warning alerts are there?", self.COUNT, hours=24)
        self.assertTrue(body["answer"].startswith("There are 3 warning alert records in the last 24 hours (the last 24 h, from "))
        self.assertTrue(body["answer"].endswith(self.NOTE_EN))
        self.assertEqual(body["metric"], "alert_records")

    def test_asking_to_show_alerts_returns_the_records_not_a_count(self):
        row = {"id": 11, "severity": "warning", "status": "open", "title": "High temperature", "asset_name": "CRAC Unit 1",
               "zone": "Server Room", "system": "HVAC", "rule_id": "HVAC_HIGH_TEMP", "first_ts": "A", "last_ts": "B",
               "incident_id": 5}
        body, shared = _post("Show me the alerts", {"records": (1, [row])})
        self.assertTrue(body["answer"].startswith("Alert records, newest first:"))
        self.assertIn("High temperature — CRAC Unit 1, Server Room", body["answer"])
        self.assertEqual(body["sources"][0]["text"], "Alert 11 — warning open, CRAC Unit 1 (HVAC, Server Room), A to B; incident 5")
        self.assertEqual(body["session_state"]["last_alert_id"], 11)
        self.assertEqual(shared.calls[-1][1]["limit"], 5)

    def test_listing_with_no_match_says_so_instead_of_a_zero_count(self):
        body, _ = _post("Show me the open alerts", {"records": (0, [])})
        self.assertEqual(body["answer"], "No alert records match that request.")

    def test_critical_alerts_are_the_dashboard_kpi_for_the_dashboard_window(self):
        events = {"alerts_raised": 9, "critical_alerts": 4}
        body, shared = _post("How many critical alerts are there?", {"events": events}, hours=48)
        self.assertEqual(body["count"], 4)
        self.assertEqual(body["metric"], "critical_alerts")
        self.assertIn("The dashboard's \"Critical events\" tile counts back from the newest stored record, so it can differ", body["answer"])
        self.assertNotIn("default", body["answer"])
        self.assertEqual([name for name, _ in shared.calls][-1], "alert_event_counts")

    def test_alerts_raised_is_a_different_number_from_critical_alerts(self):
        events = {"alerts_raised": 9, "critical_alerts": 4}
        body, _ = _post("How many alerts were raised?", {"events": events}, hours=24)
        self.assertEqual((body["count"], body["metric"]), (9, "alerts_raised"))
        body, _ = _post("How many alert records are there?", {"records": (2, [])}, hours=24)
        self.assertEqual((body["count"], body["metric"]), (2, "alert_records"))

    def test_event_counts_without_hours_say_the_default_window_was_used(self):
        body, _ = _post("How many critical alerts are there?", {"events": {"alerts_raised": 1, "critical_alerts": 1}})
        self.assertIn("No period was given, so the last 24 hours were used.", body["answer"])

    def test_empty_database_is_insufficient_not_zero(self):
        for question in ("How many critical alerts are there?", "How many open alerts are there?"):
            body, _ = _post(question, {"empty_db": True}, hours=24)
            self.assertIs(body["data_sufficient"], False, question)
            self.assertNotIn("There are 0", body["answer"])

    def test_arabic_count_has_the_same_note(self):
        body, _ = _post("كم عدد التنبيهات المفتوحة؟", self.COUNT)
        self.assertIn("سجلات تنبيهات مفتوحة", body["answer"])
        self.assertTrue(body["answer"].endswith(answers.ALERT_COUNT_NOTE["ar"]))


def _cam(offline=(), as_of="T1", unknown=(), online=0):
    return {"camera": {"as_of": as_of, "offline": [{"asset_id": i, "asset_name": n} for i, n in enumerate(offline, 1)],
                       "online": online, "unknown": list(unknown)}}


class CameraAnswerTests(unittest.TestCase):  # G-34
    def test_one_camera_singular_with_as_of(self):
        body, _ = _post("Which cameras are offline right now?", _cam(["Cam 1"], "2026-11-03 07:00:00+00"))
        self.assertEqual(body["answer"], "There is 1 offline camera as of 2026-11-03 07:00:00+00 "
                                         "(latest camera status event): Cam 1.")
        self.assertEqual(body["sources"][0]["text"], "Camera status events up to 2026-11-03 07:00:00+00 — 1 offline camera")

    def test_plural_and_zero(self):
        body, _ = _post("Which cameras are offline right now?", _cam(["Cam 1", "Cam 2"]))
        self.assertEqual(body["answer"], "There are 2 offline cameras as of T1 (latest camera status event): Cam 1, Cam 2.")
        body, _ = _post("Which cameras are offline right now?", _cam())
        self.assertEqual(body["answer"], "There are no offline cameras as of T1 (latest camera status event).")
        self.assertEqual(body["sources"][0]["text"], "Camera status events up to T1 — 0 offline cameras")

    def test_no_camera_events_is_insufficient_not_zero(self):
        body, _ = _post("Which cameras are offline right now?", _cam(as_of=None))
        self.assertIs(body["data_sufficient"], False)
        self.assertNotIn("no offline cameras", body["answer"])

    def test_cameras_without_any_status_event_are_unknown_not_online(self):
        body, _ = _post("Which cameras are offline right now?", _cam(["Cam 1"], unknown=["Cam 9"]))
        self.assertIn("1 camera(s) have no status event, so their state is unknown: Cam 9.", body["answer"])
        self.assertIs(body["data_sufficient"], False)
        body, _ = _post("Which cameras are offline right now?", _cam(as_of=None, unknown=["Cam 9"]))
        self.assertIn("cannot tell whether they are offline", body["answer"])

    def test_arabic(self):
        body, _ = _post("ما الكاميرات غير المتصلة؟", _cam(["Cam 1"]))
        self.assertEqual(body["answer"], "توجد كاميرا واحدة غير متصلة حتى T1 (آخر حدث لحالة الكاميرات): Cam 1.")


def _incidents(n):
    return [{"incident_id": i, "severity": "warning", "title": f"I{i}", "status": "open", "first_ts": "A",
             "last_ts": "B", "alert_ids": []} for i in range(1, n + 1)]


class IncidentListTests(unittest.TestCase):  # G-34, G-30, step 3
    def test_cut_short_list_says_showing_6_of_n(self):
        body, _ = _post("Are there any open incidents?", {"incidents": _incidents(6), "incident_counts": {"open": 9, "critical": 0}})
        self.assertTrue(body["answer"].startswith("Open incidents, most severe first (showing 6 of 9):"), body["answer"])
        self.assertEqual(body["count"], 9)             # the Dashboard "Open incidents" value, not the length of the list

    def test_full_list_has_no_showing_note(self):
        body, _ = _post("Are there any open incidents?", {"incidents": _incidents(2)})
        self.assertTrue(body["answer"].startswith("Open incidents, most severe first:"))
        self.assertEqual(body["count"], 2)

    def test_incident_reads_run_in_the_requested_building_scope(self):
        shared = FakeShared(incidents=_incidents(1))
        with mock.patch.object(chat_reads, "da", shared):
            _, _ = _post("Are there any open incidents?")
        for name, kwargs in shared.calls:
            if name in ("open_incident_rows", "open_incident_counts"):
                self.assertEqual((kwargs["building_id"], kwargs["allowed_systems"]), (None, None))

    def test_incidents_of_a_named_system_are_out_of_scope(self):
        for question in ("Are there any network incidents?", "Any HVAC incidents?", "List CCTV incidents",
                         "Open incidents for access control", "حوادث الشبكة"):
            body, shared = _post(question)
            self.assertEqual(body["source"], "RULES", question)
            self.assertEqual(shared.names(), [], question)


class PlainFactTests(unittest.TestCase):  # G-36
    def test_every_playbook_condition_has_plain_wording(self):
        lines = []
        for book in alert_config.PLAYBOOKS.values():
            for item in book["causes"] + book["actions"]:
                cond = item.get("requires") or item.get("when") or {}
                facts = {k: (v[1] if isinstance(v, tuple) else v) for k, v in cond.items()}
                lines += alert_config.describe(facts, cond)
        self.assertTrue(lines)
        for line in lines:
            self.assertNotRegex(alert_config.plain_fact(line), SNAKE, line)
        self.assertEqual(alert_config.plain_fact("fan_off = True"), "fan reported off: yes")
        self.assertEqual(alert_config.plain_fact("zone = Server Room"), "zone: Server Room")
        self.assertEqual(alert_config.plain_fact("standard response for this rule"), "standard response for this rule")

    def test_describe_itself_is_unchanged(self):  # the explain API keeps the raw form
        self.assertEqual(alert_config.describe({"sustained": True}, {"sustained": True}), ["sustained = True"])

    def test_fix_answer_uses_plain_reasons(self):
        rec = {"recommendations": [{"text": "Inspect the fan", "because": ["fan_off = True", "zone = Server Room"],
                                    "status": "provisional"}]}
        with mock.patch.object(answers, "recs", SimpleNamespace(recommend=lambda alert: rec)):
            body, _ = _post("How do I fix it?", {"records": (1, [{"id": 7}]), "alert": {"alert_id": 7}},
                            session_state={"last_alert_id": 7})
        self.assertIn("Inspect the fan — fan reported off: yes; zone: Server Room", body["answer"])
        self.assertEqual(body["sources"][0]["text"], "PROVISIONAL playbook suggestion: Inspect the fan — reason: "
                                                     "fan reported off: yes; zone: Server Room; source: playbook")
        self.assertNotRegex(body["answer"] + body["sources"][0]["text"], SNAKE + r"|\[\'")


class NoReadingsTests(unittest.TestCase):  # G-37
    def test_no_readings_is_not_sufficient(self):
        for question in ("Show the humidity in the lobby", "What is the temperature in the server room?"):
            body, _ = _post(question)
            self.assertIs(body["data_sufficient"], False, question)


CRAC = {"asset_id": 1, "asset_name": "CRAC Unit 1", "zone": "Server Room", "system": "HVAC", "unit": "C",
        "metric_name": "temperature", "ts": "T", "value": 40.0}
ALERT = {"id": 7, "severity": "warning", "title": "High temperature", "first_ts": "T0", "last_ts": "T", "asset_id": 1}


class HighTempAlertLabelTests(unittest.TestCase):  # G-25
    def test_answer_names_the_alert_plainly(self):
        script = {"crac": [CRAC], "alert_rows": [ALERT]}
        body, _ = _post("Is the CRAC temperature high?", script)
        self.assertIn("The high-temperature alert was raised at T0 [F2].", body["answer"])
        self.assertNotIn("HVAC_HIGH_TEMP", body["answer"])
        body, _ = _post("هل حرارة crac temperature مرتفعة؟", script)
        self.assertIn("وتم إنشاء تنبيه ارتفاع الحرارة في T0 [F2].", body["answer"])


class UnreachableCodeTests(unittest.TestCase):  # G-31
    def test_route_has_one_crac_branch_and_no_unreachable_reply(self):
        # Step 2: the keyword routing moved from answer() into _deterministic_answer(); the CRAC condition is one helper
        source = inspect.getsource(answers._deterministic_answer)
        self.assertEqual(len(re.findall(r'if _is_crac_high_question\(low\)', source)), 1)
        self.assertEqual(len(re.findall(r'"crac" in low and "temperature" in low', inspect.getsource(answers))), 1)
        self.assertNotIn("one more detail", source)


class DemoDatesTests(unittest.TestCase):  # G-35
    def test_demo_dates_are_marked(self):
        self.assertIn("# demo dates: replace before a customer install (G-35)", inspect.getsource(answers.suggested_questions))


if __name__ == "__main__":
    unittest.main()
