from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.adapters.database import db_adapter
from app.repositories.equipment_health_pg import EquipmentHealthData
from app.services import database_api


class DatabaseApiTests(unittest.TestCase):
    def test_check_ready_owns_connection_query_and_cleanup(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn) as connect:
            self.assertTrue(database_api.check_ready())

        connect.assert_called_once_with(connect_timeout=3)
        cursor.execute.assert_called_once_with("SELECT 1")
        cursor.fetchone.assert_called_once_with()
        conn.close.assert_called_once_with()

    def test_check_ready_normalizes_database_errors(self):
        class DriverFailure(Exception):
            pass

        with patch.object(db_adapter, "OPERATIONAL_ERRORS", (DriverFailure,)), \
                patch.object(db_adapter, "connect", side_effect=DriverFailure("database unavailable")):
            with self.assertRaises(db_adapter.DatabaseUnavailable):
                database_api.check_ready()

    def test_building_lookup_uses_driver_neutral_cursor(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = {"building_id": 11}
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn) as connect:
            self.assertEqual(database_api.get_building_id("BLD-A"), 11)

        connect.assert_called_once_with()
        cursor.execute.assert_called_once_with(
            "SELECT building_id FROM buildings WHERE building_code=%s", ("BLD-A",))
        cursor.fetchone.assert_called_once_with()
        conn.close.assert_called_once_with()

    def test_dashboard_filter_choices_and_scope_pairs_stay_inside_database_api(self):
        conn = MagicMock()
        options = {"systems": [{"code": "CCTV", "assets": 2}], "buildings": [],
                   "data_start": "2026-01-01T00:00:00Z", "data_end_exclusive": "2026-01-02T00:00:01Z"}
        pairs = [{"building_id": 11, "system_code": "CCTV"}]
        conn.execute.return_value.fetchall.return_value = pairs

        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "get_filter_options", return_value=options) as get_options:
            result = database_api.get_dashboard_filter_options()

        self.assertEqual(result, (options, pairs))
        get_options.assert_called_once_with(conn)
        self.assertIn("SELECT DISTINCT l.building_id, st.code AS system_code",
                      conn.execute.call_args.args[0])
        conn.close.assert_called_once_with()

    def test_dashboard_filter_route_delegates_data_reads_and_retains_rbac_filtering(self):
        from app import main

        options = {"systems": [], "buildings": [{"building_id": 11}],
                   "data_start": "start", "data_end_exclusive": "end"}
        pairs = [{"building_id": 11, "system_code": "CCTV"}]
        filtered = {**options, "buildings": []}
        authorization = object()
        request = SimpleNamespace(state=SimpleNamespace(authorization=authorization))
        with patch.object(main.database_api, "get_dashboard_filter_options", return_value=(options, pairs)) as read, \
                patch.object(main.rbac, "restrict_filter_options", return_value=filtered) as restrict:
            result = main.dashboard_filters(request)

        self.assertEqual(result, filtered)
        read.assert_called_once_with()
        restrict.assert_called_once_with(options, authorization, pairs)

    def test_dashboard_summary_runs_through_database_api(self):
        conn = MagicMock()
        summary = {"kpis": {"monitored_assets": {"value": 12}}}
        args = {"system_type": "CCTV", "building_id": 11,
                "start_time": "2026-01-01T00:00:00Z", "end_time": "2026-01-02T00:00:00Z"}
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "get_dashboard_summary", return_value=summary) as get_summary:
            self.assertEqual(database_api.get_dashboard_summary(**args), summary)
        get_summary.assert_called_once_with(conn, **args)
        conn.close.assert_called_once_with()

    def test_dashboard_summary_route_calls_a_db_api(self):
        from app import main

        summary = {"kpis": {"monitored_assets": {"value": 12}}}
        args = {"system_type": "CCTV", "building_id": 11,
                "start_time": "2026-01-01T00:00:00Z", "end_time": "2026-01-02T00:00:00Z"}
        with patch.object(main.database_api, "get_dashboard_summary", return_value=summary) as get_summary:
            self.assertEqual(main.dashboard_summary(**args), summary)
        get_summary.assert_called_once_with(**args)

    def test_chat_critical_alert_fact_uses_dashboard_window_and_count(self):
        conn = MagicMock()
        first = datetime(2026, 11, 1, tzinfo=timezone.utc)
        last = datetime(2026, 11, 3, tzinfo=timezone.utc)
        counts = {"critical_alerts": 4}
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "_data_extent", return_value=(first, last)), \
                patch.object(database_api.dashboard_core, "_alert_counts", return_value=counts) as alert_counts:
            result = database_api.get_chat_critical_alerts(24)

        self.assertEqual(result, {"critical_alerts": 4, "start": last - timedelta(hours=24),
                                  "end": last + timedelta(seconds=1), "last": last})
        alert_counts.assert_called_once_with(conn, {"system": None, "building": None,
            "start": last - timedelta(hours=24), "end": last + timedelta(seconds=1)})
        conn.close.assert_called_once_with()

    def test_chat_repair_priorities_query_is_owned_by_database_api(self):
        conn = MagicMock()
        rows = [{"incident_id": 7, "title": "AHU temperature high", "severity": "critical",
                 "status": "open", "zone": "North", "last_ts": datetime(2026, 11, 3, tzinfo=timezone.utc)}]
        conn.execute.return_value.fetchall.return_value = rows
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn):
            self.assertEqual(database_api.get_chat_repair_priorities(), rows)
        query = conn.execute.call_args.args[0]
        self.assertIn("FROM incidents i JOIN locations l", query)
        self.assertIn("WHERE i.status <> 'resolved'", query)
        self.assertIn("LIMIT 6", query)
        conn.close.assert_called_once_with()

    def test_chat_energy_aggregates_are_fetched_inside_database_api(self):
        conn = MagicMock()
        first = datetime(2026, 11, 1, tzinfo=timezone.utc)
        last = datetime(2026, 11, 3, tzinfo=timezone.utc)
        row = {"cur_avg": 110.0, "cur_n": 5, "prev_avg": 100.0, "prev_n": 4}
        conn.execute.return_value.fetchone.return_value = row
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "_data_extent", return_value=(first, last)):
            result = database_api.get_chat_energy_comparison(24)

        start, end, previous_start = last - timedelta(hours=24), last + timedelta(seconds=1), last - timedelta(hours=48)
        self.assertEqual(result, {**row, "start": start, "end": end,
                                  "previous_start": previous_start, "last": last})
        self.assertEqual(conn.execute.call_args.args[1], {"start": start, "end": end, "pstart": previous_start})
        self.assertIn("FROM v_telemetry_valid", conn.execute.call_args.args[0])
        conn.close.assert_called_once_with()

    def test_chat_cctv_rows_are_fetched_inside_database_api(self):
        conn = MagicMock()
        first = datetime(2026, 11, 1, tzinfo=timezone.utc)
        last = datetime(2026, 11, 3, tzinfo=timezone.utc)
        rows = [{"name": "Camera A", "reporting": True, "offline": False}]
        conn.execute.return_value.fetchall.return_value = rows
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "_data_extent", return_value=(first, last)):
            result = database_api.get_chat_cctv_status(24)

        start, end = last - timedelta(hours=24), last + timedelta(seconds=1)
        self.assertEqual(result, {"rows": rows, "start": start, "end": end, "last": last})
        self.assertIn("camera_offline", conn.execute.call_args.args[0])
        self.assertIn("heartbeat", conn.execute.call_args.args[0])
        self.assertEqual(conn.execute.call_args.args[1], {"start": start, "end": end})
        conn.close.assert_called_once_with()

    def test_chat_energy_aggregates_are_fetched_inside_database_api(self):
        conn = MagicMock()
        first = datetime(2026, 11, 1, tzinfo=timezone.utc)
        last = datetime(2026, 11, 3, tzinfo=timezone.utc)
        row = {"cur_avg": 110.0, "cur_n": 5, "prev_avg": 100.0, "prev_n": 4}
        conn.execute.return_value.fetchone.return_value = row
        with patch.object(database_api.dashboard_core, "open_readonly", return_value=conn), \
                patch.object(database_api.dashboard_core, "_data_extent", return_value=(first, last)):
            result = database_api.get_chat_energy_comparison(24)

        start, end, previous_start = last - timedelta(hours=24), last + timedelta(seconds=1), last - timedelta(hours=48)
        self.assertEqual(result, {**row, "start": start, "end": end,
                                  "previous_start": previous_start, "last": last})
        self.assertEqual(conn.execute.call_args.args[1], {"start": start, "end": end, "pstart": previous_start})
        self.assertIn("FROM v_telemetry_valid", conn.execute.call_args.args[0])
        conn.close.assert_called_once_with()

    def test_latest_alert_cursor_runs_query_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = {"latest_event_id": 17}
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn) as connect:
            self.assertEqual(database_api.get_latest_alert_cursor(), 17)

        connect.assert_called_once_with()
        cursor.execute.assert_called_once_with(
            "SELECT COALESCE(MAX(alert_id), 0) AS latest_event_id FROM alerts")
        cursor.fetchone.assert_called_once_with()
        conn.close.assert_called_once_with()

    def test_alert_replay_query_runs_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        rows = [{"id": 4}, {"id": 5}]
        cursor.fetchall.return_value = rows
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn) as connect:
            self.assertEqual(database_api.get_alerts_after(3, 2), rows)

        connect.assert_called_once_with()
        query = cursor.execute.call_args.args[0]
        self.assertIn("FROM alerts al", query)
        self.assertIn("WHERE al.alert_id > %s ORDER BY al.alert_id ASC LIMIT %s", query)
        self.assertEqual(cursor.execute.call_args.args[1], (3, 2))
        cursor.fetchall.assert_called_once_with()
        conn.close.assert_called_once_with()

    def test_alert_scope_lookup_runs_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        rows = [{"alert_id": 8, "building_id": 11, "system_code": "CCTV"}]
        cursor.fetchall.return_value = rows
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn) as connect:
            result = database_api.get_alert_scope_map([8])

        self.assertEqual(result, {8: {"building_id": 11, "system_code": "CCTV"}})
        connect.assert_called_once_with()
        self.assertIn("WHERE al.alert_id=ANY(%s)", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], ([8],))
        conn.close.assert_called_once_with()

    def test_empty_alert_scope_lookup_does_not_open_a_connection(self):
        with patch.object(db_adapter, "connect") as connect:
            self.assertEqual(database_api.get_alert_scope_map([]), {})
        connect.assert_not_called()

    def test_socket_alert_query_can_fetch_all_rows_after_cursor(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        rows = [{"id": 4}, {"id": 5}]
        cursor.fetchall.return_value = rows
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            self.assertEqual(database_api.get_alerts_after(3), rows)

        query, params = cursor.execute.call_args.args
        self.assertIn("WHERE al.alert_id > %s ORDER BY al.alert_id ASC", query)
        self.assertNotIn("LIMIT", query)
        self.assertEqual(params, (3,))
        conn.close.assert_called_once_with()

    def test_alert_detail_query_reads_alert_and_evidence_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        alert = {"id": 8, "title": "High temperature"}
        evidence = {"evidence": {"events": []}, "explanation": "Grounded", "explanation_source": "rules"}
        cursor.fetchone.side_effect = [alert, evidence]
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            self.assertEqual(database_api.get_alert_detail(8), {**alert, **evidence})

        calls = cursor.execute.call_args_list
        self.assertIn("WHERE al.alert_id = %s", calls[0].args[0])
        self.assertEqual(calls[0].args[1], (8,))
        self.assertIn("SELECT evidence, explanation, explanation_source FROM alerts", calls[1].args[0])
        self.assertEqual(calls[1].args[1], (8,))
        conn.close.assert_called_once_with()

    def test_alert_detail_returns_none_without_querying_evidence_when_missing(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            self.assertIsNone(database_api.get_alert_detail(999))

        cursor.execute.assert_called_once()
        conn.close.assert_called_once_with()

    def test_alert_page_applies_filters_count_and_pagination(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        rows = [{"id": 9}]
        cursor.fetchone.return_value = {"n": 3}
        cursor.fetchall.return_value = rows
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            self.assertEqual(database_api.get_alert_page(1, 2, "critical", "HVAC", "open"), (3, rows))

        self.assertEqual(cursor.execute.call_count, 2)
        count_query, count_params = cursor.execute.call_args_list[0].args
        page_query, page_params = cursor.execute.call_args_list[1].args
        self.assertIn("SELECT count(*) AS n", count_query)
        self.assertIn("ORDER BY al.first_ts DESC, al.alert_id DESC", page_query)
        self.assertIn("LIMIT %(limit)s OFFSET %(offset)s", page_query)
        self.assertEqual(count_params, page_params)
        self.assertEqual(page_params, {"sev": "critical", "sys": "HVAC", "st": "open",
                                       "building": None, "limit": 1, "offset": 2})
        conn.close.assert_called_once_with()

    def test_alert_page_resolves_building_code_and_returns_none_when_unknown(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            self.assertIsNone(database_api.get_alert_page(50, 0, building_code="UNKNOWN"))

        cursor.execute.assert_called_once_with(
            "SELECT building_id FROM buildings WHERE building_code=%s", ("UNKNOWN",))
        conn.close.assert_called_once_with()

    def test_source_liveness_page_reads_snapshot_count_and_rows_in_one_connection(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        snapshot = {"series_at": None, "source_at": None}
        rows = [{"source_code": "BMS-1", "state": "ALIVE"}]
        cursor.fetchone.side_effect = [snapshot, {"total": 4}]
        cursor.fetchall.return_value = rows
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_source_liveness_page("BLDG-1", "BMS-1", "ALIVE", 2, 1)

        self.assertEqual(result, (snapshot, 4, rows))
        self.assertEqual(cursor.execute.call_count, 3)
        count_query, count_params = cursor.execute.call_args_list[1].args
        page_query, page_params = cursor.execute.call_args_list[2].args
        self.assertIn("SELECT count(*) AS total", count_query)
        self.assertIn("ORDER BY b.building_code,ds.source_code LIMIT %s OFFSET %s", page_query)
        self.assertEqual(count_params, ["BLDG-1", "BMS-1", "ALIVE"])
        self.assertEqual(page_params, ("BLDG-1", "BMS-1", "ALIVE", 2, 1))
        conn.close.assert_called_once_with()

    def test_source_liveness_page_validates_building_on_same_connection(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_source_liveness_page("MISSING", None, None, 100, 0, True)

        self.assertIsNone(result)
        self.assertEqual(cursor.execute.call_count, 1)
        self.assertEqual(cursor.execute.call_args.args,
                         ("SELECT 1 FROM buildings WHERE building_code=%s", ("MISSING",)))
        conn.close.assert_called_once_with()

    def test_freshness_page_reads_snapshot_counts_and_page_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        snapshot = {"series_at": None, "source_at": None}
        counts = [{"freshness": "FRESH", "count": 1}]
        rows = [{"asset_code": "AHU-1", "freshness": "FRESH"}]
        cursor.fetchone.side_effect = [snapshot, {"total": 1}]
        cursor.fetchall.side_effect = [counts, rows]
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_freshness_page("BLDG-1", "BMS-1", "AHU-1", "temperature",
                                                     "FRESH", 1, 0)

        self.assertEqual(result, (snapshot, 1, counts, rows))
        self.assertEqual(cursor.execute.call_count, 4)
        count_query, count_params = cursor.execute.call_args_list[1].args
        counts_query, counts_params = cursor.execute.call_args_list[2].args
        page_query, page_params = cursor.execute.call_args_list[3].args
        self.assertIn("LEFT JOIN LATERAL", page_query)
        self.assertIn("GROUP BY f.freshness", counts_query)
        self.assertEqual(count_params, ["BLDG-1", "BMS-1", "AHU-1", "temperature", "FRESH"])
        self.assertEqual(counts_params, count_params)
        self.assertEqual(page_params, ("BLDG-1", "BMS-1", "AHU-1", "temperature", "FRESH", 1, 0))
        conn.close.assert_called_once_with()

    def test_freshness_and_data_gap_pages_filter_by_system_type_in_sql(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = {"total": 0, "series_at": None, "source_at": None}
        cursor.fetchall.return_value = []
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            database_api.get_freshness_page("BLDG-1", None, None, None, None, 10, 0, system_type_code="CCTV")
        for call in cursor.execute.call_args_list[1:]:
            query, params = call.args
            self.assertIn("st.code=%s", query)
            self.assertIn("CCTV", params)

        cursor.execute.reset_mock()
        with patch.object(db_adapter, "connect", return_value=conn):
            database_api.get_data_gap_page(None, None, None, None, None, "all", 10, 0, system_type_code="CCTV")
        for call in cursor.execute.call_args_list:
            query, params = call.args
            self.assertIn("st.code=%s", query)
            self.assertIn("CCTV", params)

    def test_freshness_page_returns_none_for_unknown_explicit_building(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_freshness_page("MISSING", None, None, None, None, 100, 0, True)

        self.assertIsNone(result)
        cursor.execute.assert_called_once_with(
            "SELECT 1 FROM buildings WHERE building_code=%s", ("MISSING",))
        conn.close.assert_called_once_with()

    def test_data_gap_page_reads_page_count_and_cause_history_inside_database_api(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        page_rows = [{"gap_id": 9, "cause": "SOURCE_SUSPECTED"}]
        history_rows = [{"gap_id": 9, "old_cause": "NO_DATA", "new_cause": "SOURCE_SUSPECTED"}]
        cursor.fetchall.side_effect = [page_rows, history_rows]
        cursor.fetchone.return_value = {"total": 4}
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context
        since = datetime(2026, 12, 1, tzinfo=timezone.utc)

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_data_gap_page("BLDG-1", "BMS-1", "AHU-1", "SOURCE_SUSPECTED",
                                                    since, "all", 2, 1)

        self.assertEqual(result, (page_rows, 4, history_rows))
        self.assertEqual(cursor.execute.call_count, 3)
        page_query, page_params = cursor.execute.call_args_list[0].args
        count_query, count_params = cursor.execute.call_args_list[1].args
        history_query, history_params = cursor.execute.call_args_list[2].args
        self.assertIn("ORDER BY g.detected_at DESC,g.gap_id DESC", page_query)
        self.assertIn("g.detected_at >= %s", count_query)
        self.assertEqual(page_params, ("BLDG-1", "BMS-1", "AHU-1", "SOURCE_SUSPECTED", since, 2, 1))
        self.assertEqual(count_params, ["BLDG-1", "BMS-1", "AHU-1", "SOURCE_SUSPECTED", since])
        self.assertIn("ORDER BY gap_id,changed_at,cause_history_id", history_query)
        self.assertEqual(history_params, ([9],))
        conn.close.assert_called_once_with()

    def test_data_gap_page_skips_history_query_for_empty_page(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = {"total": 0}
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context

        with patch.object(db_adapter, "connect", return_value=conn):
            result = database_api.get_data_gap_page(None, None, None, None, None, "open", 100, 0)

        self.assertEqual(result, ([], 0, []))
        self.assertEqual(cursor.execute.call_count, 2)
        conn.close.assert_called_once_with()

    def test_equipment_health_data_uses_database_api_connection_boundary(self):
        conn = MagicMock()
        cursor_context = MagicMock()
        cursor = MagicMock()
        cursor_context.__enter__.return_value = cursor
        conn.cursor.return_value = cursor_context
        snapshot = EquipmentHealthData(None, None, None, None, True, [])

        with patch.object(db_adapter, "connect", return_value=conn), \
                patch("app.services.database_api.fetch_equipment_health", return_value=snapshot) as fetch:
            result = database_api.get_equipment_health_data(
                hours=24, system_codes=("HVAC",), building_code="BLDG-1",
                fault_recovery_pairs=(("fault", "recovery"),), not_counted_events=("heartbeat",),
                fault_events=("hvac_fault",))

        self.assertIs(result, snapshot)
        fetch.assert_called_once_with(
            cursor, hours=24, system_codes=("HVAC",), building_code="BLDG-1",
            fault_recovery_pairs=(("fault", "recovery"),), not_counted_events=("heartbeat",),
            fault_events=("hvac_fault",))
        conn.close.assert_called_once_with()

    def test_socket_alert_helpers_use_database_api(self):
        from app import main

        db_rows = [{"id": 8, "system": "HVAC"}]
        rendered_alert = {"id": 8}
        with patch.object(database_api, "get_alerts_after", return_value=db_rows) as get_alerts, \
                patch.object(database_api, "get_latest_alert_cursor", return_value=8) as get_cursor, \
                patch.object(main.frontend_api, "_alert", return_value=rendered_alert) as render:
            self.assertEqual(main._new_alerts(7), [rendered_alert])
            self.assertEqual(main._latest_alert_id(), 8)

        get_alerts.assert_called_once_with(7)
        get_cursor.assert_called_once_with()
        render.assert_called_once_with(db_rows[0])

    def test_socket_alert_scope_helper_uses_database_api(self):
        from app import main

        expected = {8: {"building_id": 11, "system_code": "CCTV"}}
        with patch.object(database_api, "get_alert_scope_map", return_value=expected) as get_scopes:
            self.assertIs(main._alert_scope_map([8]), expected)
        get_scopes.assert_called_once_with([8])

    def test_ready_route_maps_database_api_result_to_http(self):
        from app.main import ready

        with patch("app.main.database_api.check_ready", return_value=True) as check_ready:
            self.assertEqual(ready(), {"status": "ready", "database": "up"})
        check_ready.assert_called_once_with()

    def test_ready_route_maps_database_failure_to_503(self):
        from app.main import ready
        from fastapi.responses import JSONResponse

        with patch("app.main.database_api.check_ready", side_effect=db_adapter.DatabaseUnavailable("offline")):
            response = ready()
        self.assertIsInstance(response, JSONResponse)
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
