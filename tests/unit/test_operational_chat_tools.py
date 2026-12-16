from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from app.api import chat_lite
from app.boxes.analytics.api import analytics_box
from app.boxes.chat.api import chat_box
from app.boxes.chat.impl import answers
from app.boxes.model.api import ModelReply, ToolCall


def analytics_use_case(result=None):
    return SimpleNamespace(execute=Mock(return_value=result))


class FakeProvider:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


def door_result():
    return {
        "result_id": "res_test", "tool": "doors.after_hours", "generated_at": "2026-11-08T12:00:00Z",
        "data_as_of": None, "status": "COMPLETE", "complete": True, "total_rows": 1,
        "truncated": False, "limitations": [],
        "rows": [{"building_code": "HQ", "asset_code": "D-1", "door": "North Door",
                   "evidence_refs": [{"event_id": 7, "source_event_id": "evt-7", "source_code": "reference"}]}],
    }


class OperationalChatToolTests(unittest.TestCase):
    def test_partial_empty_result_is_grounded_but_insufficient_is_explicit_boolean(self):
        partial = {**door_result(), "status": "PARTIAL", "complete": None, "canonical_complete": False,
                   "total_rows": 0, "rows": [], "limitations": ["history coverage is unconfirmed"]}
        use_case = analytics_use_case(partial)
        response = answers._operational_query(
            "Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?", "en",
            use_llm=False, analytics=use_case)
        self.assertIs(response["grounding"]["passed"], True)
        self.assertIs(response["data_sufficient"], False)
        self.assertIn("currently available", response["answer"])
        self.assertIn("Upstream history completeness is unverified", response["answer"])
        self.assertEqual(response["sources"], [])

    def test_nonempty_result_without_evidence_refs_is_not_grounded(self):
        unsupported_row = {**door_result(), "rows": [{"building_code": "HQ", "asset_code": "D-1",
            "door": "North Door", "evidence_refs": []}]}
        use_case = analytics_use_case(unsupported_row)
        response = answers._operational_query(
            "Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?", "en",
            use_llm=False, analytics=use_case)
        self.assertIs(response["grounding"]["passed"], False)
        self.assertIs(response["data_sufficient"], False)
        self.assertEqual(response["sources"], [])
        self.assertIn("missing its source evidence references", response["answer"])

    def test_unsupported_or_uncomputable_result_is_not_claimed_as_grounded_zero(self):
        unsupported = {**door_result(), "status": "UNSUPPORTED", "complete": None,
                       "total_rows": 0, "rows": [], "limitations": ["No eligible event type is configured."],
                       "limitation_codes": ["SYSTEM_NOT_ELIGIBLE_FOR_OFFLINE"]}
        use_case = analytics_use_case(unsupported)
        response = answers._operational_query(
            "Which devices were offline from 2026-11-01 through 2026-11-07?", "en",
            use_llm=False, analytics=use_case)
        self.assertIs(response["grounding"]["passed"], False)
        self.assertIs(response["data_sufficient"], False)
        self.assertIn("cannot compute", response["answer"])
        self.assertNotIn("No explicit offline-start transitions were found", response["answer"])

    def test_model_selects_only_typed_tool_and_core_calculates_result(self):
        provider = FakeProvider(ModelReply(tool_calls=(ToolCall("analyze_after_hours_doors", {
            "start_date": "2026-11-01", "end_date": "2026-11-07", "building_code": "HQ",
        }),)))
        use_case = analytics_use_case(door_result())
        response = answers._operational_query(
            "Which doors physically opened after 8:30 PM from 2026-11-01 through 2026-11-07?", "en",
            model_provider=provider, use_llm=True, analytics=use_case)
        run = use_case.execute
        self.assertEqual(response["tool_routing"], "MODEL_TOOL")
        self.assertEqual(response["result"]["result_id"], "res_test")
        self.assertEqual(response["sources"][0]["text"].split("source_event_id=")[1].split(";")[0], "evt-7")
        self.assertEqual(run.call_args.args[0], "doors.after_hours")
        self.assertEqual(run.call_args.kwargs["building_code"], "HQ")
        self.assertEqual(run.call_args.kwargs["after_local"].isoformat(timespec="minutes"), "20:30")
        self.assertEqual([tool["name"] for tool in provider.calls[0]["tools"]],
                         ["analyze_after_hours_doors", "rank_offline_devices"])

    def test_unavailable_model_uses_explicit_date_deterministic_fallback(self):
        provider = FakeProvider(error=TimeoutError("model unavailable"))
        use_case = analytics_use_case(door_result())
        response = answers._operational_query(
            "Which doors opened from 2026-11-01 through 2026-11-07?", "en",
            model_provider=provider, use_llm=True, analytics=use_case)
        run = use_case.execute
        self.assertEqual(response["tool_routing"], "DETERMINISTIC_FALLBACK")
        self.assertEqual(run.call_args.args[1].isoformat(), "2026-11-01")
        self.assertEqual(run.call_args.args[2].isoformat(), "2026-11-07")

    def test_model_cannot_select_another_analysis_or_supply_extra_arguments(self):
        provider = FakeProvider(ModelReply(tool_calls=(ToolCall("rank_offline_devices", {
            "start_date": "2026-11-01", "end_date": "2026-11-07", "sql": "SELECT * FROM event_records",
        }),)))
        use_case = analytics_use_case(door_result())
        response = answers._operational_query(
            "Which doors opened from 2026-11-01 through 2026-11-07?", "en",
            model_provider=provider, use_llm=True, analytics=use_case)
        self.assertEqual(response["tool_routing"], "DETERMINISTIC_FALLBACK")
        self.assertNotIn("SELECT", response["answer"])

    def test_model_cannot_invent_missing_dates(self):
        provider = FakeProvider(ModelReply(tool_calls=(ToolCall("analyze_after_hours_doors", {
            "start_date": "2026-11-01", "end_date": "2026-11-07",
        }),)))
        use_case = analytics_use_case()
        response = answers._operational_query(
            "Which doors opened after 8 PM?", "en", model_provider=provider, use_llm=True,
            analytics=use_case)
        self.assertFalse(response["grounding"]["passed"])
        self.assertIn("start and end date", response["answer"])
        use_case.execute.assert_not_called()


    def test_unavailable_model_says_so_in_answer_and_limitations(self):
        for lang, text, phrase in (
                ("en", "Which doors opened from 2026-11-01 through 2026-11-07?", "language model was unavailable"),
                ("ar", "ما الأبواب التي فتحت بين 2026-11-01 و 2026-11-07؟", "نموذج اللغة غير متاح")):
            use_case = analytics_use_case(door_result())
            response = answers._operational_query(
                text, lang, model_provider=FakeProvider(error=ConnectionError("down")), use_llm=True,
                analytics=use_case)
            self.assertEqual(response["tool_routing"], "DETERMINISTIC_FALLBACK")
            self.assertIs(response["grounding"]["passed"], True)
            self.assertIn(phrase, response["answer"])
            self.assertTrue(any("language model was unavailable" in item for item in response["limitations"]))
            self.assertEqual(response["result"]["limitations"], [])     # the tool result itself is untouched
            use_case.execute.assert_called_once()                   # the fallback runs the analysis once, not twice

    def test_model_unavailable_note_also_on_clarification(self):
        response = answers._operational_query(
            "Which doors opened after 8 PM?", "en", model_provider=FakeProvider(error=TimeoutError()),
            use_llm=True, analytics=analytics_use_case())
        self.assertIn("start and end date", response["answer"])
        self.assertIn("language model was unavailable", response["answer"])

    def test_model_off_or_rejected_adds_no_unavailable_note(self):
        rejected = FakeProvider(ModelReply(tool_calls=(ToolCall("analyze_after_hours_doors", {
            "start_date": "2026-10-01", "end_date": "2026-11-07"}),)))
        for provider, use_llm in ((None, False), (FakeProvider(error=TimeoutError()), False), (rejected, True)):
            response = answers._operational_query(
                "Which doors opened from 2026-11-01 through 2026-11-07?", "en", model_provider=provider,
                use_llm=use_llm, analytics=analytics_use_case(door_result()))
            self.assertNotIn("unavailable", response["answer"])
            self.assertFalse(any("unavailable" in item for item in response["limitations"]))

    def test_arabic_question_gets_arabic_analysis_answer(self):
        offline = {**door_result(), "tool": "devices.offline_frequency",
                   "rows": [{"device": "Cam 1", "offline_incidents": 2,
                             "evidence_refs": [{"event_id": 9, "source_event_id": "c-9", "source_code": "reference"}]}]}
        empty = {**offline, "rows": [], "total_rows": 0}
        for text, result in (("ما الأبواب التي فتحت بعد 8 مساء بين 2026-11-01 و 2026-11-07؟", door_result()),
                             ("ما الأجهزة الأكثر انقطاعا offline بين 2026-11-01 و 2026-11-07؟", offline),
                             ("ما الأجهزة الأكثر انقطاعا offline بين 2026-11-01 و 2026-11-07؟", empty)):
            response = answers._operational_query(text, "ar", use_llm=False,
                                                    analytics=analytics_use_case(result))
            self.assertEqual(response["language"], "ar")
            self.assertRegex(response["answer"], "[؀-ۿ]")
            self.assertNotIn("Core records", response["answer"])
            self.assertIn("2026-11-01", response["answer"])
            self.assertIn("2026-11-07", response["answer"])
        self.assertIn("1", answers._operational_query(
            "ما الأبواب التي فتحت بعد 8 مساء بين 2026-11-01 و 2026-11-07؟", "ar", use_llm=False,
            analytics=analytics_use_case(door_result()))["answer"])


class OutOfScopeReplyTests(unittest.TestCase):
    def test_out_of_scope_reply_lists_no_table_names(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI()
        app.include_router(chat_lite.create_router(chat_box(None, analytics_box(MagicMock()), identity=None, use_llm_default=False)))
        client = TestClient(app)
        for message, lang in (("What is the weather like?", "en"), ("ماذا عن الطقس؟", "ar")):
            body = client.post("/chat", json={"message": message, "use_llm": False}).json()
            self.assertEqual((body["source"], body["language"]), ("RULES", lang))
            self.assertIs(body["data_sufficient"], False)
            self.assertNotRegex(body["answer"], r"[a-z]+_[a-z]+")    # no snake_case table/column names
            for word in ("table", "جداول", "telemetry", "event_records"):
                self.assertNotIn(word, body["answer"])


if __name__ == "__main__":
    unittest.main()


class ArabicDiacriticIntentTests(unittest.TestCase):
    MARKED = "ما الأبواب التي فُتحت خارج ساعات العمل من 2026-12-06 إلى 2026-12-13؟"
    UNMARKED = "ما الأبواب التي فتحت خارج ساعات العمل من 2026-12-06 إلى 2026-12-13؟"

    def test_tashkeel_is_stripped_only_for_matching(self):
        self.assertEqual(answers._match_text("فُتِحَتْ ٱلأَبْوَابُ"), "فتحت ٱلأبواب")
        self.assertEqual(answers._match_text("Doors OPENED"), "doors opened")

    def test_marked_and_unmarked_arabic_route_to_door_analytics(self):
        for text in (self.MARKED, self.UNMARKED):
            analytics = analytics_use_case(door_result())
            response = answers._operational_query(text, "ar", use_llm=False, analytics=analytics)
            self.assertIsNotNone(response, text)
            analytics.execute.assert_called_once()
            self.assertEqual(response["source"], "DETERMINISTIC_ANALYTICS")
            self.assertIn("2026-12-06", response["answer"])
            self.assertIn("2026-12-13", response["answer"])

    def test_marked_and_unmarked_produce_the_same_call(self):
        calls = []
        for text in (self.MARKED, self.UNMARKED):
            analytics = analytics_use_case(door_result())
            answers._operational_query(text, "ar", use_llm=False, analytics=analytics)
            calls.append(analytics.execute.call_args)
        self.assertEqual(calls[0], calls[1])

    def test_original_question_is_sent_to_the_model_router(self):
        provider = FakeProvider(reply=ModelReply(tool_calls=()))
        answers._operational_query(self.MARKED, "ar", model_provider=provider, use_llm=True,
                                   analytics=analytics_use_case(door_result()))
        self.assertEqual(provider.calls[0]["messages"][-1]["content"], self.MARKED)

    def test_diacritics_do_not_hide_offline_intent_and_english_is_unchanged(self):
        offline = {**door_result(), "tool": "devices.offline_frequency", "rows": [], "total_rows": 0}
        marked = "ما الأَجهزة الأَكثر انقطاعاً offline بين 2026-11-01 و 2026-11-07؟"
        self.assertIsNotNone(answers._operational_query(marked, "ar", use_llm=False, analytics=analytics_use_case(offline)))
        self.assertIsNotNone(answers._operational_query(
            "Which doors opened after 8 PM between 2026-12-06 and 2026-12-13?", "en", use_llm=False,
            analytics=analytics_use_case(door_result())))
        self.assertIsNone(answers._operational_query("ماذا عن الطقس؟", "ar", use_llm=False,
                                                     analytics=analytics_use_case(None)))

    def test_legacy_matching_in_answer_ignores_tashkeel(self):
        from app.boxes.chat.api import ChatIn
        for message in ("اعرض الحَوَادِث", "اعرض الحوادث"):
            reads = MagicMock()
            reads.unknown_building = False
            analytics = MagicMock()
            analytics.chat_reads.return_value.__enter__.return_value = reads
            with patch.object(answers, "_incident_list", return_value={"marker": 1}) as incident_list:
                result = answers.answer(ChatIn(message=message, use_llm=False), analytics=analytics,
                                        model_provider=None, use_llm_default=False, identity=None)
            self.assertEqual(result, {"marker": 1}, message)
            incident_list.assert_called_once()
