from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.database.db_adapter import DatabaseUnavailable
from app.api import freshness_api
from tests.fakes.alerts import FakeAlerts


class DataGapsEndpointAPITests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        self.since = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.row = {
            "gap_id": 7, "building_code": "BLDG-1", "source_code": "BMS-1", "asset_code": "AHU-1",
            "record_kind": "telemetry", "metric_code": "temperature", "event_type": None,
            "gap_start": self.since, "gap_end": None, "detected_at": self.now,
            "expected_interval_seconds": 300, "opened_in_work_hours": True, "cause": "SOURCE_SUSPECTED",
            "cause_updated_at": self.now, "closed_by": None, "closed_at": None,
            "last_evaluated_at": self.now,
        }
        self.history = [{"gap_id": 7, "old_cause": "NO_DATA", "new_cause": "SOURCE_SUSPECTED",
                         "changed_at": self.now}]

    def client_for(self, get_data_gap_page):
        app = FastAPI()
        app.include_router(freshness_api.create_router(FakeAlerts(data_gap_page=get_data_gap_page)))
        return TestClient(app)

    def test_system_type_filter_is_passed_to_the_query_normalized(self):
        calls = []
        def get_page(*args, **kwargs):
            calls.append(kwargs)
            return [], 0, []
        response = self.client_for(get_page).get("/api/v1/data-gaps", params={"system_type": "cctv"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [{"system_type_code": "CCTV"}])

    def test_route_delegates_normalized_filters_and_preserves_response(self):
        calls = []
        def get_page(*args):
            calls.append(args)
            return [self.row], 1, self.history
        response = self.client_for(get_page).get("/api/v1/data-gaps", params={
            "building": "BLDG-1", "source_code": "BMS-1", "asset_code": "AHU-1",
            "cause": "source_suspected", "since": "2026-12-01T00:00:00Z", "status": "OPEN",
            "limit": 5, "offset": 0,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", "BMS-1", "AHU-1", "SOURCE_SUSPECTED",
                                  self.since, "open", 5, 0, True)])
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["cause"], "SOURCE_SUSPECTED")
        self.assertEqual(body["items"][0]["cause_history"][0]["new_cause"], "SOURCE_SUSPECTED")
        self.assertNotIn("gap_id", body["items"][0])

    def test_building_code_alias_does_not_require_existence_validation(self):
        calls = []
        response = self.client_for(lambda *args: calls.append(args) or ([], 0, [])).get(
            "/api/v1/data-gaps", params={"building_code": "BLDG-1", "status": "all"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", None, None, None, None, "all", 100, 0, False)])

    def test_mismatched_building_aliases_return_400(self):
        response = self.client_for(lambda *_args: None).get(
            "/api/v1/data-gaps", params={"building": "A", "building_code": "B"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "building and building_code filters must match."})

    def test_unknown_explicit_building_returns_400(self):
        response = self.client_for(lambda *_args: None).get(
            "/api/v1/data-gaps", params={"building": "MISSING"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Unknown building_code: MISSING."})

    def test_invalid_since_and_status_still_return_400(self):
        client = self.client_for(lambda *_args: None)
        self.assertEqual(client.get("/api/v1/data-gaps", params={"since": "bad"}).status_code, 400)
        self.assertEqual(client.get("/api/v1/data-gaps", params={"status": "bad"}).status_code, 400)

    def test_database_unavailable_returns_503(self):
        def unavailable(*_args):
            raise DatabaseUnavailable("offline")
        response = self.client_for(unavailable).get("/api/v1/data-gaps")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


if __name__ == "__main__":
    unittest.main()
