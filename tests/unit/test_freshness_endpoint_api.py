from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.database.db_adapter import DatabaseUnavailable
from app.api import freshness_api
from tests.fakes.alerts import FakeAlerts


class FreshnessEndpointAPITests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        self.snapshot = {"series_at": self.now, "source_at": self.now}
        self.row = {
            "building_code": "BLDG-1", "source_code": "BMS-1", "asset_code": "AHU-1",
            "record_kind": "telemetry", "metric_code": "temperature", "event_type": None,
            "freshness": "FRESH", "last_observed_at": self.now, "last_received_at": self.now,
            "age_seconds": 0, "expected_interval_seconds": 60, "evaluated_at": self.now,
            "open_gap_start": None, "open_gap_detected_at": None, "open_gap_expected_interval": None,
            "open_gap_opened_in_work_hours": None, "open_gap_cause": None,
        }

    def client_for(self, get_freshness_page):
        app = FastAPI()
        app.include_router(freshness_api.create_router(
            FakeAlerts(freshness_page=get_freshness_page), clock=lambda: self.now))
        return TestClient(app)

    def test_freshness_delegates_normalized_filters_and_preserves_response(self):
        calls = []
        def get_page(*args):
            calls.append(args)
            return self.snapshot, 1, [{"freshness": "FRESH", "count": 1}], [self.row]
        response = self.client_for(get_page).get("/api/v1/freshness", params={
            "building": "BLDG-1", "source_code": "BMS-1", "asset_code": "AHU-1",
            "metric_code": "temperature", "state": "fresh", "limit": 10,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", "BMS-1", "AHU-1", "temperature", "FRESH", 10, 0, True)])
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["state_counts"], {"FRESH": 1, "MISSING": 0, "STALE": 0, "UNKNOWN": 0})
        self.assertFalse(body["snapshot_stale"])
        self.assertIsNone(body["items"][0]["open_gap"])

    def test_system_type_filter_is_passed_to_the_query_normalized(self):
        calls = []
        def get_page(*args, **kwargs):
            calls.append(kwargs)
            return self.snapshot, 0, [], []
        response = self.client_for(get_page).get("/api/v1/freshness", params={
            "building": "BLDG-1", "system_type": "network"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [{"system_type_code": "NETWORKING"}])

    def test_building_code_alias_does_not_require_existence_validation(self):
        calls = []
        response = self.client_for(lambda *args: calls.append(args) or (self.snapshot, 0, [], [])).get(
            "/api/v1/freshness", params={"building_code": "BLDG-1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [("BLDG-1", None, None, None, None, 100, 0, False)])

    def test_mismatched_building_aliases_return_400(self):
        response = self.client_for(lambda *_args: None).get(
            "/api/v1/freshness", params={"building": "A", "building_code": "B"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "building and building_code filters must match."})

    def test_unknown_explicit_building_returns_400(self):
        response = self.client_for(lambda *_args: None).get(
            "/api/v1/freshness", params={"building": "MISSING"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Unknown building_code: MISSING."})

    def test_database_unavailable_returns_503(self):
        def unavailable(*_args):
            raise DatabaseUnavailable("offline")
        response = self.client_for(unavailable).get("/api/v1/freshness")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


if __name__ == "__main__":
    unittest.main()
