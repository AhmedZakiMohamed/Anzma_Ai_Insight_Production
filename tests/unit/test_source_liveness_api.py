from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.database.db_adapter import DatabaseUnavailable
from app.api import freshness_api
from tests.fakes.alerts import FakeAlerts


class SourceLivenessAPITests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        self.snapshot = {"series_at": self.now, "source_at": self.now}
        self.row = {
            "building_code": "BLDG-1", "source_code": "BMS-1", "state": "ALIVE",
            "reason_code": "RECENT_DATA", "reason_message": "Recent data received",
            "evaluated_at": self.now, "last_received_at": self.now, "age_seconds": 0,
            "expected_interval_seconds": 60, "active_series_count": 3, "stale_series_count": 0,
            "missing_series_count": 0, "mass_stale": False, "last_success_at": self.now,
            "last_error_at": None, "last_error": None, "connector_status": {"connected": True},
        }

    def client_for(self, get_liveness_page):
        app = FastAPI()
        app.include_router(freshness_api.create_router(
            FakeAlerts(source_liveness_page=get_liveness_page), clock=lambda: self.now))
        return TestClient(app)

    def test_liveness_delegates_filters_and_preserves_response(self):
        calls = []
        def get_page(*args):
            calls.append(args)
            return self.snapshot, 1, [self.row]
        response = self.client_for(get_page).get("/api/v1/sources/liveness", params={
            "building": "BLDG-1", "source_code": "BMS-1", "state": "alive", "limit": 10, "offset": 0,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", "BMS-1", "ALIVE", 10, 0, True)])
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertFalse(body["snapshot_stale"])
        self.assertEqual(body["items"][0]["state"], "ALIVE")
        self.assertEqual(body["items"][0]["connector_status"], {"connected": True})

    def test_building_code_alias_is_passed_without_explicit_validation(self):
        calls = []
        response = self.client_for(lambda *args: calls.append(args) or (self.snapshot, 0, [])).get(
            "/api/v1/sources/liveness", params={"building_code": "BLDG-1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", None, None, 100, 0, False)])

    def test_mismatched_building_aliases_return_400_without_database_call(self):
        calls = []
        response = self.client_for(lambda *args: calls.append(args)).get(
            "/api/v1/sources/liveness", params={"building": "A", "building_code": "B"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "building and building_code filters must match."})
        self.assertEqual(calls, [])

    def test_unknown_explicit_building_returns_400(self):
        response = self.client_for(lambda *_args: None).get(
            "/api/v1/sources/liveness", params={"building": "MISSING"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Unknown building_code: MISSING."})

    def test_database_unavailable_returns_503(self):
        def unavailable(*_args):
            raise DatabaseUnavailable("offline")
        response = self.client_for(unavailable).get("/api/v1/sources/liveness")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


if __name__ == "__main__":
    unittest.main()
