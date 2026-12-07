from __future__ import annotations

import unittest
from datetime import date, datetime, time, timezone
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
        from types import SimpleNamespace
        http_request = SimpleNamespace(state=SimpleNamespace())
        expected = {"tool": "doors.after_hours", "status": "PARTIAL"}
        with patch("app.api.analytics_api.execute_operational_analysis", return_value=expected) as execute:
            self.assertEqual(route.endpoint(request, http_request, None), expected)
        execute.assert_called_once_with(cursor, "doors.after_hours", date(2026, 11, 2), date(2026, 11, 2),
                                        building_code="BLD-A", after_local=time(20, 0))

    def test_analytics_api_passes_restricted_systems_to_canonical_facade(self):
        from contextlib import contextmanager
        from fastapi import FastAPI, Request
        from fastapi.testclient import TestClient
        from app.api.analytics_api import create_router
        from app.domain.rbac import Authorization, Scope

        cursor = object()

        class Connection:
            @contextmanager
            def cursor(self):
                yield cursor

        @contextmanager
        def connect():
            yield Connection()

        app = FastAPI()
        authz = Authorization(8, "security@example.test", frozenset({"analytics.run"}),
                              (Scope(None, "ACCESS_CONTROL"), Scope(None, "CCTV")))

        @app.middleware("http")
        async def add_auth(request: Request, call_next):
            request.state.authorization = authz
            return await call_next(request)

        app.include_router(create_router(connect, ()))
        payload = {"analysis": "doors.after_hours", "start_date": "2026-11-02", "end_date": "2026-11-02",
                   "building_code": "BLD-A"}
        with patch("app.api.analytics_api.execute_operational_analysis", return_value={}) as execute:
            response = TestClient(app).post("/api/v1/analytics/execute", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(execute.call_args.kwargs["systems"], ["ACCESS_CONTROL", "CCTV"])

    def test_analytics_api_uses_pair_specific_systems_from_authorization_middleware(self):
        from contextlib import contextmanager
        from fastapi import FastAPI, Request
        from fastapi.testclient import TestClient
        from app.api.analytics_api import create_router
        from app.domain.rbac import Authorization, Scope

        cursor = object()

        class Connection:
            @contextmanager
            def cursor(self):
                yield cursor

        @contextmanager
        def connect():
            yield Connection()

        app = FastAPI()
        authz = Authorization(8, "operator@example.test", frozenset({"analytics.run"}),
                              (Scope(3, "CCTV"), Scope(4, "NETWORKING")))

        @app.middleware("http")
        async def add_pair_scope(request: Request, call_next):
            request.state.authorization = authz
            request.state.rbac_systems = ["CCTV"]
            return await call_next(request)

        app.include_router(create_router(connect, ()))
        payload = {"analysis": "devices.offline_frequency", "start_date": "2026-11-02",
                   "end_date": "2026-11-02", "building_code": "BLDG-A"}
        with patch("app.api.analytics_api.execute_operational_analysis", return_value={}) as execute:
            response = TestClient(app).post("/api/v1/analytics/execute", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(execute.call_args.kwargs["systems"], ["CCTV"])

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
