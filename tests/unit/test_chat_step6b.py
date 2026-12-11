"""Mini-step 6b (G-25, G-30, G-31, G-33, G-34, G-36, G-37): chat answers say what they count, as of when, how much
is shown, and use plain words. No database: the read-only SQL helper is a fake keyed on the query text."""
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

SNAKE = r"[A-Za-z]+_[A-Za-z_]+|\bTrue\b|\bFalse\b"


def _post(message, rows=None, **body):
    rows = rows or {}

    def fake(cur, sql, params=None):
        for key, value in rows.items():
            if key in sql:
                return value
        return []

    app = FastAPI()
    app.include_router(chat_lite.create_router(chat_box(None, analytics_box(mock.MagicMock()), identity=None, use_llm_default=False)))
    with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=fake) as sql:
        body = TestClient(app).post("/chat", json={"message": message, "use_llm": False, **body}).json()
    return body, sql


class AlertCountLabelTests(unittest.TestCase):  # G-33
    COUNT = {"COUNT(*) AS n FROM alerts": [{"n": 3}]}

    def test_counts_say_alert_records_and_may_differ_from_the_dashboard(self):
        body, _ = _post("How many open alerts are there?", self.COUNT)
        self.assertEqual(body["answer"], "There are 3 open alert records in the database (all time). "
                                         "This count can differ from the dashboard's alert tiles.")
        self.assertEqual(body["sources"][0]["text"], "Alert records (open, all time) — 3 matches; "
                                                     "can differ from the dashboard's alert tiles")
        body, _ = _post("How many warning alerts are there?", self.COUNT, hours=24)
        self.assertEqual(body["answer"], "There are 3 warning alert records in the last 24 hours. "
                                         "This count can differ from the dashboard's alert tiles.")
        body, _ = _post("Show me the alerts", {"COUNT(*) AS n FROM alerts": [{"n": 1}]})
        self.assertEqual(body["answer"], "There is 1 alert record in the database (all time). "
                                         "This count can differ from the dashboard's alert tiles.")

    def test_arabic_count_has_the_same_note(self):
        body, _ = _post("كم عدد التنبيهات المفتوحة؟", self.COUNT)
        self.assertIn("سجلات تنبيهات مفتوحة", body["answer"])
        self.assertTrue(body["answer"].endswith(answers.ALERT_COUNT_NOTE["ar"]))


CAMERAS = "WITH latest AS"
LATEST = "max(er.ts)"


class CameraAnswerTests(unittest.TestCase):  # G-34
    def test_one_camera_singular_with_as_of(self):
        body, _ = _post("Which cameras are offline right now?",
                        {CAMERAS: [{"asset_id": 1, "asset_name": "Cam 1"}], LATEST: [{"ts": "2026-11-03 07:00:00+00"}]})
        self.assertEqual(body["answer"], "There is 1 offline camera as of 2026-11-03 07:00:00+00 "
                                         "(latest camera status event): Cam 1.")
        self.assertEqual(body["sources"][0]["text"], "Camera status events up to 2026-11-03 07:00:00+00 — 1 offline camera")

    def test_plural_and_zero(self):
        body, _ = _post("Which cameras are offline right now?",
                        {CAMERAS: [{"asset_id": 1, "asset_name": "Cam 1"}, {"asset_id": 2, "asset_name": "Cam 2"}],
                         LATEST: [{"ts": "T1"}]})
        self.assertEqual(body["answer"], "There are 2 offline cameras as of T1 (latest camera status event): Cam 1, Cam 2.")
        body, _ = _post("Which cameras are offline right now?", {LATEST: [{"ts": "T1"}]})
        self.assertEqual(body["answer"], "There are no offline cameras as of T1 (latest camera status event).")
        self.assertEqual(body["sources"][0]["text"], "Camera status events up to T1 — 0 offline cameras")

    def test_no_camera_events_is_insufficient_not_zero(self):
        body, _ = _post("Which cameras are offline right now?", {LATEST: [{"ts": None}]})
        self.assertIs(body["data_sufficient"], False)
        self.assertNotIn("no offline cameras", body["answer"])

    def test_arabic(self):
        body, _ = _post("ما الكاميرات غير المتصلة؟", {CAMERAS: [{"asset_id": 1, "asset_name": "Cam 1"}], LATEST: [{"ts": "T1"}]})
        self.assertEqual(body["answer"], "توجد كاميرا واحدة غير متصلة حتى T1 (آخر حدث لحالة الكاميرات): Cam 1.")


def _incidents(n):
    return [{"incident_id": i, "severity": "warning", "title": f"I{i}", "status": "open", "first_ts": "A",
             "last_ts": "B", "alert_ids": []} for i in range(1, n + 1)]


class IncidentListTests(unittest.TestCase):  # G-34, G-30
    def test_cut_short_list_says_showing_6_of_n(self):
        body, _ = _post("Are there any open incidents?", {"LIMIT 6": _incidents(6), "COUNT(*) AS n FROM incidents": [{"n": 9}]})
        self.assertTrue(body["answer"].startswith("Open incidents, most severe first (showing 6 of 9):"), body["answer"])

    def test_full_list_has_no_showing_note_and_no_count_query(self):
        body, sql = _post("Are there any open incidents?", {"LIMIT 6": _incidents(2)})
        self.assertTrue(body["answer"].startswith("Open incidents, most severe first:"))
        self.assertFalse(any("COUNT" in c.args[1] for c in sql.call_args_list))

    def test_incidents_of_a_named_system_are_out_of_scope(self):
        for question in ("Are there any network incidents?", "Any HVAC incidents?", "List CCTV incidents",
                         "Open incidents for access control", "حوادث الشبكة"):
            body, sql = _post(question)
            self.assertEqual(body["source"], "RULES", question)
            sql.assert_not_called()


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
        with mock.patch.object(chat_reads, "da", SimpleNamespace(get_alert=lambda cur, alert_id: {"alert_id": 7})), \
                mock.patch.object(answers, "recs", SimpleNamespace(recommend=lambda alert: rec)):
            body, _ = _post("How do I fix it?", session_state={"last_alert_id": 7})
        self.assertIn("Inspect the fan — fan reported off: yes; zone: Server Room", body["answer"])
        self.assertEqual(body["sources"][0]["text"], "PROVISIONAL playbook suggestion: Inspect the fan — reason: "
                                                     "fan reported off: yes; zone: Server Room; source: playbook")
        self.assertNotRegex(body["answer"] + body["sources"][0]["text"], SNAKE + r"|\[\'")


class NoReadingsTests(unittest.TestCase):  # G-37
    def test_no_readings_is_not_sufficient(self):
        for question in ("Show the humidity in the lobby", "What is the temperature in the server room?"):
            body, _ = _post(question)
            self.assertIs(body["data_sufficient"], False, question)


CRAC = {"asset_id": 1, "asset_name": "CRAC Unit 1", "zone": "Server Room", "system": "HVAC",
        "metric_name": "temperature", "ts": "T", "value": 40.0}
ALERT = {"alert_id": 7, "severity": "warning", "title": "High temperature", "first_ts": "T0", "last_ts": "T", "asset_id": 1}


class HighTempAlertLabelTests(unittest.TestCase):  # G-25
    def test_answer_names_the_alert_plainly(self):
        rows = {"FROM telemetry_records": [CRAC], "FROM alerts": [ALERT]}
        body, _ = _post("Is the CRAC temperature high?", rows)
        self.assertIn("The high-temperature alert was raised at T0 [F2].", body["answer"])
        self.assertNotIn("HVAC_HIGH_TEMP", body["answer"])
        body, _ = _post("هل حرارة crac temperature مرتفعة؟", rows)
        self.assertIn("وتم إنشاء تنبيه ارتفاع الحرارة في T0 [F2].", body["answer"])


class UnreachableCodeTests(unittest.TestCase):  # G-31
    def test_route_has_one_crac_branch_and_no_unreachable_reply(self):
        source = inspect.getsource(answers.answer)
        self.assertEqual(len(re.findall(r'if "crac" in low and "temperature" in low', source)), 1)
        self.assertNotIn("one more detail", source)


class DemoDatesTests(unittest.TestCase):  # G-35
    def test_demo_dates_are_marked(self):
        self.assertIn("# demo dates: replace before a customer install (G-35)", inspect.getsource(answers.suggested_questions))


if __name__ == "__main__":
    unittest.main()
