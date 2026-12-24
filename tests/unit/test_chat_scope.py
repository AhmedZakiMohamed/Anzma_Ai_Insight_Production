"""Chat scope: one role row covering everything is the only 'unrestricted' (docs/RBAC_ENFORCEMENT.md)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import chat_lite
from tests.fakes import wire_shapes
from app.boxes.analytics.api import analytics_box
from app.boxes.analytics.impl import chat_reads
from tests.fakes.shared_reads import FakeShared
from app.boxes.chat.api import chat_box
from app.boxes.chat.impl import answers
from app.boxes.identity.impl.rbac import Authorization, Scope, chat_scope_error, restrict_filter_options
from app.boxes.analytics.impl.use_case import AnalyticsBuildingNotFound

MIXED = Authorization(1, "u@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, None), Scope(None, "HVAC")))
ALL = Authorization(1, "u@x", frozenset({"chat.use", "analytics.run", "alerts.view", "incidents.view", "equipment.view", "dashboard.view"}), (Scope(None, None),))
DOORS = "doors opened after 8 PM 2025-01-01 2025-01-02"


class DbDown(Exception):
    pass


def _client(authz, use_case=None, connect=None):
    app = FastAPI()

    @app.middleware("http")
    async def set_authz(request, call_next):
        request.state.authorization = authz
        return await call_next(request)

    real = analytics_box(SimpleNamespace(connection=connect) if connect else mock.MagicMock())
    analytics = SimpleNamespace(execute=use_case.execute, chat_reads=real.chat_reads) if use_case else real
    app.include_router(chat_lite.create_router(chat_box(None, analytics, identity=None, use_llm_default=False, db_errors=(DbDown,))))
    return TestClient(app, raise_server_exceptions=False)


def _result():
    return {"tool": "doors.after_hours", "status": "COMPLETE", "complete": True, "total_rows": 0,
            "truncated": False, "limitations": [], "rows": [], "data_as_of": None,
            "limitation_codes": [], "limitation_details": []}


class UnrestrictedDefinitionTests(unittest.TestCase):
    def test_mixed_scope_is_not_unrestricted(self):
        self.assertFalse(MIXED.is_unrestricted)
        self.assertTrue(ALL.is_unrestricted)
        self.assertFalse(Authorization(1, "u", frozenset(), ()).is_unrestricted)

    def test_chat_scope_error_for_mixed_user(self):
        self.assertIsNone(chat_scope_error(ALL, {"message": "how many alerts today"}))
        self.assertIsNotNone(chat_scope_error(MIXED, {"message": "how many alerts today", "building_code": "B7"}, 7))

    def test_filter_options_for_mixed_user_are_narrowed(self):
        pairs = [{"building_id": 7, "system_code": "CCTV"}, {"building_id": 8, "system_code": "HVAC"},
                 {"building_id": 9, "system_code": "CCTV"}]
        result = {"buildings": [{"building_id": b} for b in (7, 8, 9)],
                  "systems": [{"code": "CCTV"}, {"code": "HVAC"}], "data_start": "x", "data_end_exclusive": "y"}
        out = restrict_filter_options(result, MIXED, pairs)
        self.assertEqual([b["building_id"] for b in out["buildings"]], [7, 8])
        self.assertIsNone(out["data_start"])
        full = {"buildings": [1], "systems": [1], "data_start": "x"}
        self.assertEqual(restrict_filter_options(dict(full), ALL, pairs), full)


class ChatPathTests(unittest.TestCase):
    def test_mixed_user_never_takes_the_unscoped_path(self):
        shared = FakeShared()
        with mock.patch.object(chat_reads, "da", shared):
            for question in ("how many alerts today", "list incidents"):
                response = _client(MIXED).post("/chat", json={"message": question})
                self.assertEqual(response.status_code, 403, question)
                self.assertEqual(response.json()["detail"]["code"], "AUTH_SCOPE_REQUIRED")
        self.assertEqual(shared.names(), [])      # a restricted caller reads nothing through the shared reads

    def test_unrestricted_user_still_takes_the_unscoped_path(self):
        with mock.patch.object(answers, "_alert_count_answer", return_value=wire_shapes.chat_reply("ALL")):
            response = _client(ALL).post("/chat", json={"message": "how many alerts today"})
        self.assertEqual(response.json(), wire_shapes.chat_reply("ALL"))

    def test_unrestricted_user_building_code_reaches_the_tool(self):
        use_case = SimpleNamespace(execute=mock.Mock(return_value=_result()))
        _client(ALL, use_case).post("/chat", json={"message": DOORS, "building_code": "KNOWN"})
        self.assertEqual(use_case.execute.call_args.kwargs["building_code"], "KNOWN")

    def test_unrestricted_user_unknown_building_gets_cannot_compute(self):
        use_case = SimpleNamespace(execute=mock.Mock(side_effect=AnalyticsBuildingNotFound("Unknown building_code: NOPE.")))
        response = _client(ALL, use_case).post("/chat", json={"message": DOORS, "building_code": "NOPE"})
        self.assertEqual(response.json()["answer"], "I cannot compute this query: Unknown building_code: NOPE.")

    def test_unrestricted_building_filter_scopes_the_shared_reads(self):
        shared = FakeShared(records=(3, []))
        with mock.patch.object(chat_reads, "da", shared):
            response = _client(ALL).post("/chat", json={"message": "how many open alerts are there", "building_code": "B7"})
        self.assertIn("There are 3 open alert records", response.json()["answer"])
        record_calls = [kw for name, kw in shared.calls if name == "alert_record_page"]
        self.assertEqual([kw["building_id"] for kw in record_calls], [7])     # the building code became the building scope
        self.assertTrue(all(kw["allowed_systems"] is None for kw in record_calls))

    def test_unknown_building_filter_is_reported_never_answered_unscoped(self):
        shared = FakeShared(records=(3, []))
        with mock.patch.object(chat_reads, "da", shared):
            response = _client(ALL).post("/chat", json={"message": "how many open alerts are there", "building_code": "NOPE"})
        self.assertIn("do not know that building code", response.json()["answer"])
        self.assertNotIn("alert_record_page", shared.names())

    def test_database_error_text_is_not_sent_to_the_client(self):
        def down(*_):
            raise DbDown("password=hunter2 host=10.0.0.5")
        response = _client(ALL, connect=down).post("/chat", json={"message": "how many alerts today"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("hunter2", response.text)


if __name__ == "__main__":
    unittest.main()
