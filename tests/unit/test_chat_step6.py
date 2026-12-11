"""Step 6 (R3-5 + G-18..G-24, G-28): /ask and chat_facts are gone; questions without a checked tool get one
out-of-scope reply; evidence sources are user-level; counts say their window; suggested questions are answerable
for the caller. No database: cursors, tools and the auth backend are fakes."""
import importlib.util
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
from app.boxes.identity.impl.rbac import Authorization, Scope

# SQL keywords, snake_case table/column/config names, rule ids, the config module, field-style key=value,
# and the old "verified in database:" prefix that echoed queries
INTERNAL = (r"\bSELECT\b|\bFROM\b|\bJOIN\b|\bWHERE\b|[A-Za-z]+_[A-Za-z_]+|alert_config|\bT\[|\w=|"
            r"verified in database")
DOORS_ONLY = Authorization(1, "u@x", frozenset({"chat.use"}), (Scope(7, "ACCESS_CONTROL"),))
CCTV_ONLY = Authorization(2, "c@x", frozenset({"chat.use"}), (Scope(None, "CCTV"),))
MIXED = Authorization(3, "m@x", frozenset({"chat.use"}), (Scope(7, None), Scope(None, "HVAC")))


def _client(use_case=None, authz=None):
    app = FastAPI()

    @app.middleware("http")
    async def set_authz(request, call_next):
        if authz is not None:
            request.state.authorization = authz
        return await call_next(request)

    real = analytics_box(mock.MagicMock())
    analytics = SimpleNamespace(execute=use_case.execute, chat_reads=real.chat_reads) if use_case else real
    app.include_router(chat_lite.create_router(chat_box(None, analytics, identity=None, use_llm_default=False)))
    return TestClient(app)


def _post(message, use_case=None, **body):
    return _client(use_case).post("/chat", json={"message": message, "use_llm": False, **body}).json()


class LegacyPathRemovedTests(unittest.TestCase):
    def test_chat_facts_module_is_gone(self):
        self.assertIsNone(importlib.util.find_spec("app.api.chat_facts"))
        self.assertFalse(hasattr(answers, "chat_facts"))

    def test_ask_route_returns_404_with_auth_off(self):
        from app import main
        self.assertNotIn("/ask", {getattr(r, "path", None) for r in main.api.routes})
        with mock.patch.object(main.container.identity, "auth_disabled", True):
            response = TestClient(main.api).post("/ask", json={"question": "Why is the CRAC temperature high?"})
        self.assertEqual(response.status_code, 404)

    def test_ask_with_auth_on_is_401_or_403_and_reaches_no_handler(self):
        """Owner decision 2026-12-09: with auth on, /ask is refused before routing (fail closed on unmapped paths)."""
        from app import main
        from app.boxes.identity.impl import rbac
        from app.boxes.identity.impl.auth_service import Principal
        everything = frozenset(p for _, _, perm in rbac._POLICIES for p in
                               ((perm,) if isinstance(perm, str) else perm or ()))
        admin = Authorization(31, "admin@example.test", everything, (Scope(None, None),))
        with mock.patch.object(main.container.identity, "auth_disabled", False), \
                mock.patch.object(main.container.identity, "resolve_principal",
                                  return_value=Principal("user", 31, "admin@example.test", "Admin", 5)), \
                mock.patch.object(rbac, "load_authorization", return_value=admin), \
                mock.patch("app.boxes.db.impl.connection.connect", return_value=mock.MagicMock()), \
                mock.patch.object(main.container.alerts, "detect", side_effect=AssertionError("handler reached")), \
                mock.patch.object(main.container.alerts, "explain_alert", side_effect=AssertionError("handler reached")):
            client = TestClient(main.api)
            anonymous = client.post("/ask", json={"question": "Why is the CRAC temperature high?"})
            signed_in = client.post("/ask", json={"question": "Why is the CRAC temperature high?"},
                                    headers={"Authorization": "Bearer token"})
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(signed_in.status_code, 403, signed_in.text)
        self.assertEqual(signed_in.json()["detail"]["message"], "API endpoint has no registered permission policy.")

    def test_ask_has_no_rbac_policy(self):
        from app.boxes.identity.impl import rbac
        self.assertIs(rbac.route_permission("POST", "/ask"), rbac.UNMAPPED)

    def test_dead_code_is_gone(self):  # G-22, G-26
        for name in ("_agent_answer", "_schema_text", "get_schema", "_schema_snapshot", "AGENT_TOOLS",
                     "_agent_system_prompt", "_numbers_grounded", "_explain_by_pipeline", "pipeline"):
            self.assertFalse(hasattr(answers, name), name)


class OutOfScopeReplyTests(unittest.TestCase):
    # former chat_facts questions and owner decision G-24 (fault / status / building / issue / critical alerts)
    QUESTIONS = ("What is the CCTV availability percentage?", "What are the repair priorities?",
                 "How did energy consumption change?", "How is the HVAC doing?", "What is the weather like?",
                 "Tell me a joke please", "What is the current building status?", "What is the status?",
                 "What were the recent faults?", "Are there any network issues?", "What is wrong with the building?",
                 "How many critical alerts are there?", "Show me the faults", "Any problems?")

    def test_questions_without_a_checked_tool_get_the_out_of_scope_reply(self):
        with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=AssertionError("no query expected")):
            for question in self.QUESTIONS:
                body = _post(question, hours=24)
                self.assertEqual(body["answer"], answers.OUT_OF_SCOPE["en"], question)
                self.assertEqual((body["source"], body["data_sufficient"], body["sources"]), ("RULES", False, []))

    def test_arabic_out_of_scope_reply(self):
        with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=AssertionError("no query expected")):
            for question in ("ماذا عن الطقس؟", "ما حالة المبنى؟", "كم عدد التنبيهات الحرجة؟", "هل توجد مشكلة؟"):
                body = _post(question)
                self.assertEqual((body["answer"], body["language"]), (answers.OUT_OF_SCOPE["ar"], "ar"), question)

    def test_wording_is_owner_approved_without_yet_or_fixed_dates(self):
        self.assertTrue(answers.OUT_OF_SCOPE["en"].startswith("That is outside what I can answer"))
        for text in answers.OUT_OF_SCOPE.values():
            self.assertNotRegex(text, r"\d{4}-\d{2}-\d{2}|\byet\b|ذلك بعد")

    def test_show_is_not_matched_as_how(self):  # G-19
        body = _post("Show equipment health")
        self.assertEqual((body["answer"], body["source"]), (answers.OUT_OF_SCOPE["en"], "RULES"))


def _door_result():
    return {"tool": "doors.after_hours", "status": "COMPLETE", "complete": True, "total_rows": 0, "truncated": False,
            "limitations": [], "rows": [], "data_as_of": None, "limitation_codes": [], "limitation_details": []}


class SuggestedQuestionsTests(unittest.TestCase):
    def test_every_suggested_question_reaches_a_checked_path(self):
        questions = _client().get("/chat/questions").json()["questions"]
        self.assertTrue(questions)
        use_case = SimpleNamespace(execute=mock.Mock(return_value=_door_result()))
        with mock.patch.object(chat_reads, "_run_readonly_sql", return_value=[]):
            for question in questions:
                body = _post(question, use_case)
                self.assertNotEqual(body["source"], "RULES", question)
                self.assertNotEqual(body["answer"], answers.OUT_OF_SCOPE["en"], question)

    def test_restricted_users_get_only_the_tool_questions_their_scope_allows(self):  # G-28
        doors, offline = _client().get("/chat/questions").json()["questions"][:2]
        self.assertIn("doors", doors)
        self.assertIn("offline", offline)
        self.assertEqual(_client(authz=DOORS_ONLY).get("/chat/questions").json()["questions"], [doors])
        self.assertEqual(_client(authz=CCTV_ONLY).get("/chat/questions").json()["questions"], [offline])
        self.assertEqual(_client(authz=MIXED).get("/chat/questions").json()["questions"], [doors, offline])
        use_case = SimpleNamespace(execute=mock.Mock(return_value=_door_result()))
        response = _client(use_case, authz=DOORS_ONLY).post("/chat", json={"message": doors, "building_code": "B7"})
        self.assertEqual(response.status_code, 200)   # the scoped path answers it, never AUTH_SCOPE_REQUIRED


CRAC = {"asset_id": 1, "asset_name": "CRAC Unit 1", "zone": "Server Room", "system": "HVAC",
        "metric_name": "temperature", "ts": "2026-11-03 11:00:00+00", "value": 40.0}
ALERT = {"alert_id": 7, "severity": "warning", "title": "High temperature", "first_ts": "2026-11-03 10:00:00+00",
         "last_ts": "2026-11-03 11:00:00+00", "asset_id": 1}
INCIDENT = {"incident_id": 5, "severity": "warning", "title": "CRAC hot", "status": "open",
            "first_ts": "2026-11-03 10:00:00+00", "last_ts": "2026-11-03 11:00:00+00", "alert_ids": [7, 8]}


def _post_with(message, rows, **body):
    def fake(cur, sql, params=None):
        if "ORDER BY name" in sql:          # asset / location name lookups: no exact target
            return []
        if "max(er.ts)" in sql:              # latest camera status event (G-34)
            return [{"ts": "T1"}]
        if "FROM alerts" in sql and "COUNT" in sql:
            return [{"n": 3}]
        if "FROM alerts" in sql:
            return rows.get("alert", [])
        return rows.get("main", [])
    with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=fake):
        return _post(message, **body)


class EvidenceSourcesTests(unittest.TestCase):  # G-18
    def test_sources_hide_sql_tables_rule_ids_config_keys_and_fields(self):
        cases = {
            "How many warning alerts are there?": {},
            "How many open alerts are there?": {},
            "Which cameras are offline right now?": {"main": [{"asset_id": 1, "asset_name": "Cam 1"}]},
            "Which cameras are down?": {},
            "Are there any incidents?": {},
            "Are there any open incidents?": {"main": [INCIDENT]},
            "Is the CRAC temperature high?": {"main": [CRAC], "alert": [ALERT]},
            "What is the CRAC temperature?": {},
            "What is the temperature in the lobby?": {"main": [CRAC]},
            "Show the humidity in the lobby": {},
        }
        for message, rows in cases.items():
            body = _post_with(message, rows)
            self.assertTrue(body["sources"], message)
            for source in body["sources"]:
                self.assertNotRegex(source["text"], INTERNAL, message)

    def test_regex_catches_the_old_styles(self):
        for old in ("verified in database: incident 5 | open", "derived_by=PLAYBOOK", "target='lobby'",
                    "SELECT count(*) FROM alerts"):
            self.assertRegex(old, INTERNAL)

    def test_playbook_sources_are_plain(self):
        rec = {"recommendations": [{"text": "Check the CRAC filter", "basis": "High temperature",
                                    "status": "draft", "derived_by": "PLAYBOOK"}]}
        with mock.patch.object(chat_reads, "da", SimpleNamespace(get_alert=lambda cur, alert_id: ALERT)), \
                mock.patch.object(answers, "recs", SimpleNamespace(recommend=lambda alert: rec)):
            body = _post("How do I fix it?", session_state={"last_alert_id": 7})
        self.assertEqual(body["sources"][0]["text"],
                         "PROVISIONAL playbook suggestion: Check the CRAC filter — reason: High temperature; "
                         "source: playbook")

    def test_sources_keep_what_was_checked_and_how_many(self):
        body = _post_with("How many warning alerts are there?", {}, hours=24)
        self.assertEqual(body["sources"][0]["text"], "Alert records (warning, last 24 hours) — 3 matches; "
                                                     "can differ from the dashboard's alert tiles")
        body = _post_with("Is the CRAC temperature high?", {"main": [CRAC], "alert": [ALERT]})
        self.assertIn("Temperature readings for CRAC Unit 1", body["sources"][0]["text"])
        self.assertIn("40.00C", body["sources"][0]["text"])
        self.assertIn("High temperature", body["sources"][1]["text"])
        body = _post_with("Are there any open incidents?", {"main": [INCIDENT]})
        self.assertEqual(body["sources"][0]["text"], "Incident 5 — open from 2026-11-03 10:00:00+00 to "
                                                     "2026-11-03 11:00:00+00; linked alerts: 7, 8")
        body = _post_with("What is the temperature in the lobby?", {"main": [CRAC]})
        self.assertEqual(body["sources"][0]["text"],
                         "Temperature readings for CRAC Unit 1 — latest 40.00 at 2026-11-03 11:00:00+00")
        body = _post_with("Show the humidity in the lobby", {})
        self.assertEqual(body["sources"][0]["text"], "Humidity readings for that asset or zone — no readings")


NOTE = " This count can differ from the dashboard's alert tiles."  # G-33


class CountWindowTests(unittest.TestCase):  # G-24: every remaining count says its window
    def test_open_alert_count_without_hours_says_all_time(self):
        body = _post_with("How many open alerts are there?", {})
        self.assertEqual(body["answer"], "There are 3 open alert records in the database (all time)." + NOTE)
        self.assertEqual(body["sources"][0]["text"], "Alert records (open, all time) — 3 matches; "
                                                     "can differ from the dashboard's alert tiles")
        body = _post_with("كم عدد التنبيهات المفتوحة؟", {})
        self.assertIn("كل السجلات المخزنة", body["answer"])

    def test_open_alert_count_with_hours_uses_them(self):
        body = _post_with("How many open alerts are there?", {}, hours=24)
        self.assertEqual(body["answer"], "There are 3 open alert records in the last 24 hours." + NOTE)


class MetricTargetTests(unittest.TestCase):  # G-20
    def test_location_match_beats_an_asset_name_containing_it(self):
        def fake(cur, sql, params=None):
            if "FROM assets ORDER BY" in sql:
                return [{"asset_id": 1, "name": "Server Room Reader"}]
            if "FROM locations" in sql:
                return [{"location_id": 2, "name": "Server Room"}]
            return [{"sql": sql, "params": params}]
        with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=fake):
            row, status = chat_reads._metric_latest(None, "temperature", "server room")
        self.assertEqual(status, "ok")
        self.assertIn("l.name = %s", row["sql"])
        self.assertEqual(row["params"], ("temperature", "Server Room"))

    def test_whole_asset_name_still_wins(self):
        def fake(cur, sql, params=None):
            if "FROM assets ORDER BY" in sql:
                return [{"asset_id": 1, "name": "CRAC Unit 1"}]
            if "FROM locations" in sql:
                return [{"location_id": 2, "name": "CRAC Unit 1 Hall"}]
            return [{"params": params}]
        with mock.patch.object(chat_reads, "_run_readonly_sql", side_effect=fake):
            row, _ = chat_reads._metric_latest(None, "temperature", "crac unit 1")
        self.assertEqual(row["params"], ("temperature", "CRAC Unit 1"))


class ArabicReasonTests(unittest.TestCase):  # G-21
    def test_arabic_cannot_compute_says_the_reason_is_in_english(self):
        body = answers._operational_query("ما الأبواب التي فتحت بعد 8 مساء بين 2026-11-05 و 2026-11-01؟",
                                          "ar", use_llm=False,
                                          analytics=SimpleNamespace(execute=mock.Mock()))
        self.assertIn(answers.AR_REASON_NOTE, body["answer"])
        self.assertIn("end_date must be on or after start_date", body["answer"])


if __name__ == "__main__":
    unittest.main()
