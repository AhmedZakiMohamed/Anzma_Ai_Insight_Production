"""Step 2: model-driven selection among the registered operational Chat tools, validated and executed by backend code.

The model is always a mock here (no Ollama, no network, no database). What is pinned: the registry, the strict argument
validation, backend-side date resolution, scope/permission checks, the deterministic fallback and the honest replies.
These tests do NOT measure how well qwen2.5:7b picks tools; they prove that whatever it returns is validated, and that an
unusable selection never becomes an invented answer."""
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.boxes.chat.api import ChatIn
from app.boxes.chat.impl import answers, tool_router
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.boxes.model.api import ModelReply, ToolCall

TODAY = date(2026, 12, 13)
RESTRICTED = Authorization(1, "u@x", frozenset({"chat.use", "analytics.run"}), (Scope(7, "ACCESS_CONTROL"),))
EXPECTED = {"analyze_after_hours_doors", "rank_offline_devices", "count_alerts", "list_open_incidents",
            "list_offline_cameras", "get_latest_reading"}


def door_result(evidence=True):
    refs = [{"event_id": 7, "source_event_id": "evt-7", "source_code": "reference"}] if evidence else []
    return {"result_id": "r1", "tool": "doors.after_hours", "generated_at": "2026-12-13T10:00:00Z", "data_as_of": None,
            "status": "COMPLETE", "complete": True, "total_rows": 1, "truncated": False, "limitations": [],
            "limitation_codes": [], "limitation_details": [],
            "rows": [{"building_code": "HQ", "asset_code": "D-1", "door": "North Door", "evidence_refs": refs}]}


def offline_result():
    refs = [{"event_id": 9, "source_event_id": "c-9", "source_code": "reference"}]
    return {**door_result(), "tool": "devices.offline_frequency",
            "rows": [{"device": "Cam 1", "offline_incidents": 2, "evidence_refs": refs}]}


class Provider:
    def __init__(self, *calls, error=None, content=""):
        self.calls, self.error, self.reply = [], error, ModelReply(content=content, tool_calls=tuple(calls))

    def complete(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


def tool(name, **args):
    return Provider(ToolCall(name, args))


def make_env(result=None):
    reads = MagicMock()
    reads.unknown_building = False                       # the scope of the session is honoured
    reads.system_allowed.return_value = True
    reads.alert_records.return_value = (4, [], None)     # (total, rows, window): alert RECORDS
    reads.alert_event_counts.return_value = {"alerts_raised": 7, "critical_alerts": 4, "start": "S", "end": "E"}   # Dashboard KPIs
    reads.open_incident_count.return_value = 1
    reads.open_incidents.return_value = [{"incident_id": 5, "severity": "critical", "title": "Chiller trip", "status": "open",
                                          "first_ts": "T0", "last_ts": "T1", "alert_ids": [11]}]
    reads.camera_status.return_value = {"as_of": "2026-12-13T09:00:00Z", "online": 2, "unknown": [],
                                        "offline": [{"asset_id": 3, "asset_name": "Cam North"}]}
    reads.metric_latest.return_value = ({"asset_name": "Server Room Sensor", "ts": "T9", "value": 24.5}, "ok")
    analytics = MagicMock()
    analytics.execute.return_value = result if result is not None else door_result()
    analytics.chat_reads.return_value.__enter__.return_value = reads
    return analytics, reads


def ask(message, provider, analytics, *, authorization=None, **body):
    with patch.object(tool_router, "today_local", return_value=TODAY):
        return answers.answer(ChatIn(message=message, use_llm=body.pop("use_llm", True), **body), analytics=analytics,
                              model_provider=provider, use_llm_default=True, identity=MagicMock(),
                              authorization=authorization)


class RegistryTests(unittest.TestCase):
    def test_registry_is_the_fixed_six_and_each_declaration_is_strict(self):
        self.assertEqual(set(tool_router.REGISTRY), EXPECTED)
        declared = tool_router.model_tools()
        self.assertEqual([t["name"] for t in declared], list(tool_router.REGISTRY))
        for spec in declared:
            self.assertEqual(spec["parameters"]["type"], "object")
            self.assertIn("properties", spec["parameters"])

    def test_only_the_two_analytics_tools_are_callable_by_a_restricted_user(self):
        for name, spec in tool_router.REGISTRY.items():
            if name in ("analyze_after_hours_doors", "rank_offline_devices"):
                tool_router.authorize(spec, RESTRICTED)
            else:
                with self.assertRaises(tool_router.ToolNotPermitted):
                    tool_router.authorize(spec, RESTRICTED)
            tool_router.authorize(spec, None)       # auth off / deployment token: unrestricted

    def test_authorize_allows_every_tool_when_there_is_no_authorization(self):
        # Pins current behaviour: authorization None means sign-in is disabled (ANZMA_AUTH_DISABLED, a local-development
        # mode that Config's validate_security refuses unless ANZMA_ENVIRONMENT=local), so no scope exists to check.
        for spec in tool_router.REGISTRY.values():
            self.assertIsNone(tool_router.authorize(spec, None))

    def test_prompt_is_versioned_and_covers_both_languages(self):
        self.assertIn("Arabic", tool_router.ROUTER_PROMPT)
        self.assertIn("no tool", tool_router.ROUTER_PROMPT)
        self.assertIn("never", tool_router.ROUTER_PROMPT.lower())


class ArgumentValidationTests(unittest.TestCase):
    def test_valid_arguments_per_tool(self):
        v = tool_router.validate_arguments
        self.assertEqual(v("analyze_after_hours_doors", {"start_date": "2026-11-01", "end_date": "2026-11-07",
                                                          "building_code": "HQ", "period": None}),
                         {"start_date": "2026-11-01", "end_date": "2026-11-07", "building_code": "HQ"})
        self.assertEqual(v("rank_offline_devices", {"period": "last_7_days", "system": "cctv"}),
                         {"period": "last_7_days", "system": "CCTV"})
        self.assertEqual(v("count_alerts", {"severity": "Warning", "open_only": True, "hours": "24"}),
                         {"severity": "warning", "open_only": True, "hours": 24})
        self.assertEqual(v("list_open_incidents", {}), {})
        self.assertEqual(v("list_offline_cameras", {}), {})
        self.assertEqual(v("get_latest_reading", {"metric": "humidity", "target": "Server Room"}),
                         {"metric": "humidity", "target": "Server Room"})

    def test_invalid_arguments_are_rejected(self):
        bad = [("execute_sql", {"sql": "DROP TABLE alerts"}),
               ("analyze_after_hours_doors", {"start_date": "2026-11-01", "sql": "SELECT 1"}),
               ("analyze_after_hours_doors", {"start_date": "01/11/2026"}),
               ("analyze_after_hours_doors", {"period": "last_week"}),
               ("rank_offline_devices", {"system": "HVAC"}),
               ("analyze_after_hours_doors", {"system": "CCTV"}),            # system exists only on the offline ranking
               ("count_alerts", {"hours": 500}), ("count_alerts", {"hours": 0}), ("count_alerts", {"hours": True}),
               ("count_alerts", {"open_only": "yes"}), ("count_alerts", {"severity": "fatal"}),
               ("list_open_incidents", {"limit": 5}),
               ("get_latest_reading", {"metric": "temperature"}),
               ("get_latest_reading", {"metric": "pressure", "target": "Lobby"}),
               ("get_latest_reading", {"metric": "temperature", "target": "x'; DROP TABLE assets;--"}),
               ("get_latest_reading", {"metric": "temperature", "target": "%"}),
               ("get_latest_reading", {"metric": "temperature", "target": "a" * 65}),
               ("count_alerts", "not an object")]
        for name, args in bad:
            with self.assertRaises(tool_router.InvalidSelection, msg=(name, args)):
                tool_router.validate_arguments(name, args)


class DateResolutionTests(unittest.TestCase):
    def test_relative_periods_are_resolved_by_code(self):
        r = tool_router.resolve_period
        self.assertEqual(r("today", TODAY), (TODAY, TODAY))
        self.assertEqual(r("yesterday", TODAY), (date(2026, 12, 12), date(2026, 12, 12)))
        self.assertEqual(r("last_7_days", TODAY), (date(2026, 12, 7), TODAY))
        self.assertEqual(r("last_30_days", TODAY), (date(2026, 11, 14), TODAY))
        self.assertEqual(r("this_month", TODAY), (date(2026, 12, 1), TODAY))
        self.assertEqual(r("last_month", TODAY), (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(r("last_month", date(2027, 1, 5)), (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(r("last_month", date(2028, 3, 31)), (date(2028, 2, 1), date(2028, 2, 29)))

    def test_today_uses_the_building_timezone(self):
        # 23:30 UTC on the 12th is already the 13th at UTC+2 (Config BUILDING_TIMEZONE)
        self.assertEqual(tool_router.today_local(datetime(2026, 12, 12, 23, 30, tzinfo=timezone.utc)), date(2026, 12, 13))

    def test_explicit_dates_win_and_must_match_the_model(self):
        text = "doors between 2026-11-01 and 2026-11-07"
        self.assertEqual(tool_router.resolve_dates(text, {}, TODAY), (date(2026, 11, 1), date(2026, 11, 7)))
        self.assertEqual(tool_router.resolve_dates(text, {"start_date": "2026-11-01", "end_date": "2026-11-07"}, TODAY),
                         (date(2026, 11, 1), date(2026, 11, 7)))
        with self.assertRaises(tool_router.InvalidSelection):
            tool_router.resolve_dates(text, {"start_date": "2026-10-01"}, TODAY)

    def test_arabic_indic_digits_and_single_date(self):
        self.assertEqual(tool_router.explicit_dates("من ٢٠٢٦-١١-٠١ إلى ٢٠٢٦-١١-٠٧"), ["2026-11-01", "2026-11-07"])
        self.assertEqual(tool_router.resolve_dates("doors on 2026-11-03", {"start_date": "2026-11-03", "end_date": "2026-11-03"}, TODAY),
                         (date(2026, 11, 3), date(2026, 11, 3)))

    def test_invented_dates_and_impossible_dates_are_rejected_and_missing_means_ask(self):
        with self.assertRaises(tool_router.InvalidSelection):
            tool_router.resolve_dates("doors after hours", {"start_date": "2026-11-01", "end_date": "2026-11-07"}, TODAY)
        with self.assertRaises(tool_router.InvalidSelection):
            tool_router.resolve_dates("doors between 2026-02-30 and 2026-03-01", {}, TODAY)
        self.assertIsNone(tool_router.resolve_dates("doors after hours", {}, TODAY))
        # model-resolved dates are ignored when a supported period is given: code resolves the period
        self.assertEqual(tool_router.resolve_dates("doors yesterday", {"period": "yesterday"}, TODAY),
                         (date(2026, 12, 12), date(2026, 12, 12)))


class SelectToolTests(unittest.TestCase):
    def test_outcomes(self):
        sel = tool_router.select_tool("q", tool("count_alerts", open_only=True))
        self.assertEqual((sel.status, sel.tool, sel.args), ("tool", "count_alerts", {"open_only": True}))
        self.assertEqual(tool_router.select_tool("q", Provider()).status, "none")
        self.assertEqual(tool_router.select_tool("q", Provider(ToolCall("count_alerts", {}), ToolCall("list_open_incidents", {}))).status, "invalid")
        self.assertEqual(tool_router.select_tool("q", tool("execute_sql", sql="x")).status, "invalid")
        err = tool_router.select_tool("q", Provider(error=TimeoutError("secret-host:11434")))
        self.assertEqual((err.status, err.reason), ("unavailable", "TimeoutError"))      # type name only, never the message

    def test_request_carries_the_unmodified_question_the_registry_and_the_options_profile(self):
        provider = Provider()
        text = "ما الأبواب التي فُتحت أمس؟"
        tool_router.select_tool(text, provider)
        call = provider.calls[0]
        self.assertEqual(call["messages"][-1], {"role": "user", "content": text})     # diacritics preserved
        self.assertEqual(call["tools"], tool_router.model_tools())
        self.assertEqual(call["options"]["temperature"], 0)


class ToolExecutionTests(unittest.TestCase):
    """Each registered tool, in English, Arabic, Arabic with diacritics and mixed language (the model reply is mocked)."""

    def test_after_hours_doors_with_explicit_dates_building_and_clock(self):
        for text, lang in (("Which doors opened after 8:30 PM from 2026-11-01 to 2026-11-07?", "en"),
                           ("ما الأبواب التي فتحت بعد 8:30 مساء من 2026-11-01 إلى 2026-11-07؟", "ar"),
                           ("ما الأبواب التي فُتِحَتْ بعد 8:30 مساءً من ٢٠٢٦-١١-٠١ إلى ٢٠٢٦-١١-٠٧؟", "ar"),
                           ("Which أبواب opened after 8:30 PM من 2026-11-01 to 2026-11-07?", "en")):
            analytics, _ = make_env()
            out = ask(text, tool("analyze_after_hours_doors", start_date="2026-11-01", end_date="2026-11-07",
                                 building_code="HQ"), analytics)
            call = analytics.execute.call_args
            self.assertEqual(call.args, ("doors.after_hours", date(2026, 11, 1), date(2026, 11, 7)), text)
            self.assertEqual(call.kwargs["building_code"], "HQ")
            self.assertEqual(call.kwargs["after_local"].isoformat(timespec="minutes"), "20:30")
            self.assertIsNone(call.kwargs["systems"])
            self.assertEqual(out["tool_routing"], "MODEL_TOOL")
            self.assertTrue(out["grounding"]["passed"])
            self.assertEqual(out["sources"][0]["text"].split("source_event_id=")[1].split(";")[0], "evt-7")
            self.assertEqual(out["language"], "ar" if lang == "ar" or "أبواب" in text else "en")

    def test_relative_period_is_resolved_in_code_for_both_analytics_tools(self):
        analytics, _ = make_env()
        out = ask("ما الأبواب التي فُتحت أمس خارج ساعات العمل؟", tool("analyze_after_hours_doors", period="yesterday"), analytics)
        self.assertEqual(analytics.execute.call_args.args[1:], (date(2026, 12, 12), date(2026, 12, 12)))
        self.assertEqual(out["language"], "ar")
        analytics, _ = make_env(offline_result())
        ask("Which devices dropped offline most in the last 7 days?", tool("rank_offline_devices", period="last_7_days"), analytics)
        self.assertEqual(analytics.execute.call_args.args, ("devices.offline_frequency", date(2026, 12, 7), TODAY))

    def test_offline_ranking_system_scope_is_passed_and_named(self):
        analytics, _ = make_env(offline_result())
        out = ask("Which CCTV devices went offline most in the last 30 days?",
                  tool("rank_offline_devices", period="last_30_days", system="CCTV", building_code="HQ"), analytics)
        self.assertEqual(analytics.execute.call_args.kwargs["systems"], ["CCTV"])
        self.assertEqual(analytics.execute.call_args.kwargs["building_code"], "HQ")
        self.assertIn("CCTV devices only", out["answer"])

    def test_request_building_overrides_the_models_building(self):
        analytics, _ = make_env()
        ask("Doors after hours from 2026-11-01 to 2026-11-07", tool("analyze_after_hours_doors", start_date="2026-11-01",
            end_date="2026-11-07", building_code="OTHER"), analytics, building_code="MAIN")
        self.assertEqual(analytics.execute.call_args.kwargs["building_code"], "MAIN")

    def test_count_alerts_variants(self):
        open_statuses = ["open", "acknowledged"]
        cases = [("How many open alerts are there?", {"open_only": True}, (None, open_statuses, None)),
                 ("كم عدد التنبيهات المفتوحة؟", {"open_only": True}, (None, open_statuses, None)),
                 ("كَمْ عَدَدُ التَّنْبِيهَاتِ التحذيرية؟", {"severity": "warning"}, ("warning", None, None)),
                 ("How many info alerts in the last 24 hours?", {"severity": "info", "hours": 24}, ("info", None, 24)),
                 ("how many alerts في آخر 12 ساعة", {"hours": 12}, (None, None, 12))]
        for text, args, (severity, statuses, hours) in cases:
            analytics, reads = make_env()
            out = ask(text, tool("count_alerts", **args), analytics)
            reads.alert_records.assert_called_once_with(severity=severity, statuses=statuses, hours=hours)
            self.assertEqual((out["tool_routing"], out["count"]), ("MODEL_TOOL", 4), text)
            self.assertIn(answers.ALERT_COUNT_NOTE[out["language"]], out["answer"])      # the KI-024 caveat is kept

    def test_request_hours_override_the_models_hours(self):
        analytics, reads = make_env()
        ask("How many alerts?", tool("count_alerts", hours=6), analytics, hours=48)
        reads.alert_records.assert_called_once_with(severity=None, statuses=None, hours=48)

    def test_critical_alert_count_is_the_dashboard_kpi_not_a_record_count(self):
        for text in ("How many critical alerts?", "كم عدد التنبيهات الحرجة؟"):
            analytics, reads = make_env()
            out = ask(text, tool("count_alerts", severity="critical"), analytics)
            reads.alert_records.assert_not_called()                 # a different metric: no record count
            reads.alert_event_counts.assert_called_once_with(24)    # the dashboard default window, said in the answer
            self.assertEqual((out["source"], out["count"], out["metric"]), ("DATABASE", 4, "critical_alerts"), text)
            self.assertEqual(out["tool_routing"], "MODEL_TOOL")

    def test_open_incidents(self):
        for text in ("Are there any open incidents?", "هل توجد حوادث مفتوحة؟", "هَلْ تُوجَدُ حَوَادِثُ مفتوحة؟"):
            analytics, reads = make_env()
            out = ask(text, tool("list_open_incidents"), analytics)
            reads.open_incidents.assert_called_once()
            self.assertEqual((out["tool_routing"], out["count"]), ("MODEL_TOOL", 1), text)
            self.assertEqual(out["session_state"], {"last_incident_id": 5})
            self.assertIn("Chiller trip", out["answer"])

    def test_incident_list_with_a_system_word_is_refused_not_unfiltered(self):
        analytics, reads = make_env()
        out = ask("Any open HVAC incidents?", tool("list_open_incidents"), analytics)
        reads.open_incidents.assert_not_called()
        self.assertEqual((out["source"], out["data_sufficient"]), ("RULES", False))

    def test_offline_cameras(self):
        for text in ("Which cameras are offline right now?", "ما الكاميرات غير المتصلة الآن؟"):
            analytics, reads = make_env()
            out = ask(text, tool("list_offline_cameras"), analytics)
            self.assertEqual((out["tool_routing"], out["count"]), ("MODEL_TOOL", 1), text)
            self.assertIn("Cam North", out["answer"])
            self.assertEqual(out["session_state"], {"last_assets": ["Cam North"]})

    def test_an_alert_question_naming_a_camera_is_answered_from_alerts_not_camera_state(self):
        for use_llm in (False, True):       # keyword routing, and a model that picks the camera tool anyway
            analytics, reads = make_env()
            out = ask("What alerts are open for camera 02?", tool("list_offline_cameras"), analytics, use_llm=use_llm)
            reads.camera_status.assert_not_called()
            self.assertEqual(out["metric"], "alert_records", use_llm)
            self.assertIn("cannot filter by one asset or system", out["answer"], use_llm)

    def test_an_alert_question_without_a_device_or_system_gets_no_filter_note(self):
        analytics, _ = make_env()
        out = ask("How many open alerts are there?", tool("count_alerts", open_only=True), analytics)
        self.assertNotIn("cannot filter", out["answer"])

    def test_latest_reading(self):
        for text, args, metric, target in (
                ("What is the temperature in the server room?", {"metric": "temperature", "target": "Server Room"}, "temperature", "Server Room"),
                ("درجة حرارة غرفة السيرفر", {"metric": "temperature", "target": "Server Room"}, "temperature", "Server Room"),
                ("ما الرُّطُوبَةُ في Lobby؟", {"metric": "humidity", "target": "Lobby"}, "humidity", "Lobby")):
            analytics, reads = make_env()
            out = ask(text, tool("get_latest_reading", **args), analytics)
            reads.metric_latest.assert_called_once_with(metric, target)
            self.assertEqual((out["tool_routing"], out["metric"], out["value"]), ("MODEL_TOOL", metric, 24.5), text)
            self.assertIn("Server Room Sensor", out["answer"])      # the matched asset is named, not the model's target

    def test_crac_high_question_keeps_the_threshold_comparison(self):
        analytics, reads = make_env()
        reads.crac_latest_temperature.return_value = [{"asset_id": 2, "asset_name": "CRAC Unit 1", "zone": "Server Room",
                                                       "value": 31.0, "ts": "T5"}]
        reads.latest_high_temp_alert.return_value = []
        out = ask("Is the CRAC temperature high?", tool("get_latest_reading", metric="temperature", target="CRAC Unit 1"), analytics)
        reads.metric_latest.assert_not_called()
        self.assertIn("warning threshold", out["answer"])
        self.assertIn("threshold", out)


class AmbiguousAndUnsupportedTests(unittest.TestCase):
    def test_missing_period_asks_instead_of_guessing(self):
        for text in ("Which doors opened after 8 PM?", "ما الأبواب التي فتحت بعد 8 مساء؟"):
            analytics, _ = make_env()
            out = ask(text, tool("analyze_after_hours_doors"), analytics)
            analytics.execute.assert_not_called()
            self.assertEqual((out["grounding"]["passed"], out["data_sufficient"], out["tool_routing"]), (False, False, "MODEL_TOOL"))
            self.assertRegex(out["answer"], "start and end date|تاريخ البداية والنهاية")

    def test_bare_hour_without_am_pm_asks(self):
        analytics, _ = make_env()
        out = ask("Which doors opened after 8 on 2026-11-01 to 2026-11-02?", tool("analyze_after_hours_doors",
                  start_date="2026-11-01", end_date="2026-11-02"), analytics)
        analytics.execute.assert_not_called()
        self.assertIn("AM or PM", out["answer"])

    def test_reading_without_a_target_is_a_clarification_not_a_crash(self):
        reads = MagicMock()
        reads.metric_latest.return_value = (None, "no_target")
        out = answers._metric_core(reads, "en", "temperature", "")
        self.assertEqual((out["grounding"]["passed"], out["data_sufficient"]), (False, False))
        self.assertIn("Which asset or zone", out["answer"])
        # legacy keyword path with no target used to raise TypeError on the missing row
        analytics, reads = make_env()
        reads.metric_latest.return_value = (None, "no_target")
        out = ask("What is the temperature?", Provider(), analytics, use_llm=False)
        self.assertIn("Which asset or zone", out["answer"])

    def test_model_chooses_no_tool_for_an_unsupported_question(self):
        for text, lang in (("What is the weather like?", "en"), ("ما حالة الطقس اليوم؟", "ar")):
            analytics, reads = make_env()
            provider = Provider(content="It is sunny.")      # free text is never shown to the user
            out = ask(text, provider, analytics)
            self.assertEqual((out["source"], out["language"], out["data_sufficient"]), ("RULES", lang, False))
            self.assertNotIn("sunny", out["answer"])
            analytics.execute.assert_not_called()
            reads.alert_records.assert_not_called()

    def test_model_wrongly_picks_a_tool_for_a_control_request_is_still_only_a_read(self):
        analytics, reads = make_env()
        out = ask("Turn off the CRAC unit", tool("list_open_incidents"), analytics)
        self.assertNotIn("turned off", out["answer"].lower())      # the only effect is a read-only incident list


class InvalidOrUnauthorizedSelectionTests(unittest.TestCase):
    def test_invalid_selections_fall_back_to_deterministic_routing_and_execute_nothing_unvalidated(self):
        door_q = "Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?"
        cases = [tool("execute_sql", sql="DROP TABLE alerts"),
                 tool("analyze_after_hours_doors", start_date="2026-11-01", end_date="2026-11-07", sql="SELECT 1"),
                 tool("analyze_after_hours_doors", start_date="2026-10-01", end_date="2026-11-07"),      # not the user's dates
                 Provider(ToolCall("analyze_after_hours_doors", {"start_date": "2026-11-01", "end_date": "2026-11-07"}),
                          ToolCall("count_alerts", {}))]
        for provider in cases:
            analytics, reads = make_env()
            out = ask(door_q, provider, analytics)
            self.assertEqual(out["tool_routing"], "DETERMINISTIC_FALLBACK")
            analytics.execute.assert_called_once()
            self.assertEqual(analytics.execute.call_args.args[1:], (date(2026, 11, 1), date(2026, 11, 7)))
            reads.alert_records.assert_not_called()

    def test_invalid_alert_selection_never_reaches_the_read(self):
        for args in ({"hours": 9999}, {"severity": "fatal"}, {"query": "1=1"}):
            analytics, reads = make_env()
            out = ask("Show me the weather", tool("count_alerts", **args), analytics)
            reads.alert_records.assert_not_called()
            self.assertEqual(out["source"], "RULES")

    def test_building_filter_scopes_the_shared_reads_instead_of_being_refused(self):
        analytics, reads = make_env()
        out = ask("How many open alerts?", tool("count_alerts", open_only=True), analytics, building_code="MAIN")
        analytics.chat_reads.assert_called_once_with(building_code="MAIN", allowed_systems=None)
        reads.alert_records.assert_called_once()
        self.assertEqual(out["count"], 4)

    def test_unknown_building_is_reported_not_answered_unscoped(self):
        analytics, reads = make_env()
        reads.unknown_building = True
        out = ask("How many open alerts?", tool("count_alerts", open_only=True), analytics, building_code="NOPE")
        reads.alert_records.assert_not_called()
        self.assertIs(out["data_sufficient"], False)
        self.assertIn("do not know that building code", out["answer"])

    def test_restricted_user_never_reaches_the_model_or_the_unscoped_reads(self):
        analytics, reads = make_env()
        provider = tool("count_alerts", open_only=True)
        with self.assertRaises(answers.ChatScopeRequired):
            ask("How many open alerts are there?", provider, analytics, authorization=RESTRICTED)
        self.assertEqual(provider.calls, [])
        reads.alert_records.assert_not_called()

    def test_selected_tool_not_permitted_is_not_executed(self):
        analytics, reads = make_env()
        selection = tool_router.Selection("tool", "count_alerts", {})
        out = answers._run_selected_tool(selection, "How many alerts?", "en", ChatIn(message="How many alerts?"),
                                         analytics=analytics, authorization=RESTRICTED)
        self.assertIsNone(out)
        reads.alert_records.assert_not_called()


class FallbackTests(unittest.TestCase):
    def test_unavailable_model_falls_back_and_says_so_for_every_path(self):
        questions = ["How many open alerts are there?", "Are there any open incidents?",
                     "Which doors opened after 8 PM from 2026-11-01 through 2026-11-07?", "What is the weather like?"]
        for error in (ConnectionError("down"), TimeoutError(), RuntimeError("provider bug hunter2")):
            for text in questions:
                analytics, _ = make_env()
                out = ask(text, Provider(error=error), analytics)
                self.assertIn("language model was unavailable", out["answer"], text)
                self.assertNotIn("hunter2", out["answer"])
        analytics, reads = make_env()
        out = ask("How many open alerts are there?", Provider(error=ConnectionError()), analytics)
        reads.alert_records.assert_called_once_with(severity=None, statuses=["open", "acknowledged"], hours=None)   # real, deterministic count
        self.assertEqual(out["count"], 4)

    def test_no_model_or_llm_off_does_not_call_the_model_and_adds_no_note(self):
        analytics, _ = make_env()
        provider = tool("count_alerts")
        out = ask("How many open alerts are there?", provider, analytics, use_llm=False)
        self.assertEqual(provider.calls, [])
        self.assertNotIn("unavailable", out["answer"])
        self.assertNotIn("tool_routing", out)      # keyword answers keep their Step 1 shape
        out = answers.answer(ChatIn(message="How many open alerts are there?"), analytics=analytics, model_provider=None,
                             use_llm_default=True, identity=MagicMock())
        self.assertNotIn("unavailable", out["answer"])

    def test_fix_follow_up_with_session_alert_skips_the_model(self):
        analytics, reads = make_env()
        provider = tool("list_open_incidents")
        reads.get_alert.return_value = None
        out = ask("How do I fix it?", provider, analytics, session_state={"last_alert_id": 12})
        self.assertEqual(provider.calls, [])
        reads.get_alert.assert_called_once_with(12)
        self.assertFalse(out["grounding"]["passed"])      # the unknown alert is reported, not invented

    def test_model_failure_never_fabricates_a_success(self):
        analytics, _ = make_env()
        out = ask("Which doors opened after 8 PM?", Provider(error=TimeoutError()), analytics)
        analytics.execute.assert_not_called()
        self.assertFalse(out["grounding"]["passed"])
        self.assertIn("start and end date", out["answer"])


class MissingEvidenceTests(unittest.TestCase):
    def test_result_rows_without_evidence_are_not_grounded_on_the_model_path(self):
        analytics, _ = make_env(door_result(evidence=False))
        out = ask("Doors after hours from 2026-11-01 to 2026-11-07", tool("analyze_after_hours_doors",
                  start_date="2026-11-01", end_date="2026-11-07"), analytics)
        self.assertEqual((out["grounding"]["passed"], out["data_sufficient"], out["sources"]), (False, False, []))
        self.assertIn("missing its source evidence references", out["answer"])

    def test_unsupported_analysis_is_reported_not_claimed_as_zero(self):
        analytics, _ = make_env({**offline_result(), "status": "UNSUPPORTED", "rows": [], "total_rows": 0, "complete": None,
                                 "limitations": ["No eligible event type is configured."]})
        out = ask("Which devices went offline most yesterday?", tool("rank_offline_devices", period="yesterday"), analytics)
        self.assertFalse(out["grounding"]["passed"])
        self.assertIn("cannot compute", out["answer"])
        self.assertNotIn("No explicit offline-start", out["answer"])

    def test_no_camera_events_and_no_readings_are_insufficient_not_zero(self):
        analytics, reads = make_env()
        reads.camera_status.return_value = {"as_of": None, "offline": [], "online": 0, "unknown": []}
        out = ask("Which cameras are offline?", tool("list_offline_cameras"), analytics)
        self.assertEqual((out["data_sufficient"], out["grounding"]["passed"], out["count"]), (False, False, 0))
        reads.metric_latest.return_value = (None, "no_data")
        out = ask("Humidity in the lobby", tool("get_latest_reading", metric="humidity", target="Lobby"), analytics)
        self.assertEqual((out["data_sufficient"], out["count"]), (False, 0))
        self.assertIn("no humidity data", out["answer"])

    def test_empty_incident_list_is_an_honest_zero(self):
        analytics, reads = make_env()
        reads.open_incidents.return_value = []
        reads.open_incident_count.return_value = 0
        out = ask("Any open incidents?", tool("list_open_incidents"), analytics)
        self.assertEqual(out["count"], 0)
        self.assertIn("no open incidents", out["answer"])


class DiacriticsStillWorkOnTheKeywordPathTests(unittest.TestCase):
    def test_step1_matching_is_unchanged(self):
        self.assertEqual(answers._match_text("فُتِحَتْ"), "فتحت")
        analytics, _ = make_env()
        out = ask("ما الأبواب التي فُتحت خارج ساعات العمل من 2026-12-06 إلى 2026-12-13؟", Provider(), analytics, use_llm=False)
        analytics.execute.assert_called_once()
        self.assertEqual(out["source"], "DETERMINISTIC_ANALYTICS")

    def test_arabic_indic_dates_work_on_the_keyword_path(self):
        analytics, _ = make_env()
        ask("ما الأبواب التي فتحت بين ٢٠٢٦-١١-٠١ و ٢٠٢٦-١١-٠٧؟", Provider(), analytics, use_llm=False)
        self.assertEqual(analytics.execute.call_args.args[1:], (date(2026, 11, 1), date(2026, 11, 7)))


if __name__ == "__main__":
    unittest.main()
