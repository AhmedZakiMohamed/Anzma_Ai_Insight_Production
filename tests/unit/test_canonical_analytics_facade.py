from __future__ import annotations

import unittest
from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.services.analytics import canonical


class Cursor:
    def __init__(self, result_sets):
        self.result_sets = list(result_sets)
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchall(self):
        return self.result_sets.pop(0)


class EnvelopeResult:
    def __init__(self, body):
        self.body = body

    def to_dict(self):
        return self.body


def body(tool, *, rows, status="PARTIAL", columns=None):
    return {
        "result_id": "canonical-1", "tool": tool,
        "parameters": {"building": "BLD-A"}, "data_as_of": None,
        "generated_at": "2026-11-28T12:00:00Z", "source_ids": ["SRC-A"],
        "complete": False, "quality": None, "truncated": False,
        "columns": columns or [], "rows": rows, "total_rows": len(rows),
        "limitations": [{"code": "COMPLETION_NOT_CONFIRMED", "message": "coverage unknown"}],
        "query_version": "1", "trace_id": "trace-1", "status": status,
    }


class CanonicalAnalyticsFacadeTests(unittest.TestCase):
    def test_analytics_api_route_delegates_to_the_shared_canonical_facade(self):
        from contextlib import contextmanager
        from app.api import analytics_api

        cursor = object()

        class Connection:
            @contextmanager
            def cursor(self):
                yield cursor

        @contextmanager
        def connect():
            yield Connection()

        route = next(route for route in analytics_api.create_router(connect).routes
                     if route.path == "/api/v1/analytics/execute")
        request = analytics_api.AnalyticsRequest(analysis="doors.after_hours", start_date=date(2026, 11, 2),
                                                 end_date=date(2026, 11, 2), building_code="BLD-A")
        http_request = SimpleNamespace(state=SimpleNamespace(principal=None))
        expected = {"tool": "doors.after_hours", "status": "PARTIAL"}
        with patch("app.api.analytics_api.execute_operational_analysis", return_value=expected) as execute:
            self.assertEqual(route.endpoint(request, http_request), expected)
        execute.assert_called_once_with(cursor, "doors.after_hours", date(2026, 11, 2), date(2026, 11, 2),
                                        building_code="BLD-A", after_local=time(20, 0), systems=None)

    def test_door_api_presentation_uses_canonical_result_and_keeps_source_evidence(self):
        cursor = Cursor([
            [{"building_code": "BLD-A"}],
            [{"event_id": "41", "source_event_id": "upstream-41", "ts": datetime(2026, 11, 2, 18, tzinfo=timezone.utc),
              "source_code": "SRC-A", "asset_code": "D-1", "asset_name": "North Door",
              "location_name": "Lobby", "building_code": "BLD-A", "building_name": "Building A",
              "timezone": "Africa/Cairo", "local_ts": datetime(2026, 11, 2, 20)}],
        ])
        canonical_row = {"building_code": "BLD-A", "asset_code": "D-1", "asset_name": "North Door",
                         "opening_count": 1, "evidence_refs": [{"kind": "event_record", "id": "41",
                         "event_type": "door_opened", "observed_at": "2026-11-02T18:00:00Z"}]}
        with patch.object(canonical, "run_doors_after_hours", return_value=EnvelopeResult(
                body("doors.after_hours", rows=[canonical_row]))) as run:
            result = canonical.execute_operational_analysis(cursor, "doors.after_hours", date(2026, 11, 2),
                                                            date(2026, 11, 2), building_code="BLD-A")
        run.assert_called_once()
        self.assertEqual(result["status"], "PARTIAL")
        self.assertIsNone(result["complete"])
        self.assertFalse(result["canonical_complete"])
        self.assertEqual(result["total_rows"], 1)
        self.assertEqual(result["rows"][0]["observed_at_local"], "2026-11-02T20:00:00")
        self.assertEqual(result["rows"][0]["evidence_refs"][0]["source_event_id"], "upstream-41")
        self.assertEqual(result["rows"][0]["canonical_values"], canonical_row)
        self.assertEqual(result["canonical_query_version"], "1")

    def test_unscoped_request_runs_domain_tool_for_each_building(self):
        cursor = Cursor([[{"building_code": "BLD-A"}, {"building_code": "BLD-B"}], []])
        a = body("devices.offline_frequency", rows=[{
            "building_code": "BLD-A", "asset_code": "CAM-A", "asset_name": "Camera A",
            "outages_started_in_period": 1, "sessions": [{"started_in_period": True,
                "evidence_refs": [{"kind": "event_record", "id": "101", "event_type": "camera_offline"}]}],
            "evidence_refs": [{"kind": "event_record", "id": "101", "event_type": "camera_offline"}],
        }])
        b = body("devices.offline_frequency", rows=[])
        with patch.object(canonical, "run_devices_offline_frequency", side_effect=[EnvelopeResult(a), EnvelopeResult(b)]) as run:
            result = canonical.execute_operational_analysis(cursor, "devices.offline_frequency", date(2026, 11, 2),
                                                            date(2026, 11, 2))
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].kwargs["building"], "BLD-A")
        self.assertEqual(run.call_args_list[1].kwargs["building"], "BLD-B")
        self.assertEqual([(row["asset_code"], row["offline_incidents"]) for row in result["rows"]], [("CAM-A", 1)])
        self.assertEqual(result["status"], "PARTIAL")


if __name__ == "__main__":
    unittest.main()
