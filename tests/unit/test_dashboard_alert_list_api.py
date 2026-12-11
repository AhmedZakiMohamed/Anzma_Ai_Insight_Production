from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.database.db_adapter import DatabaseUnavailable
from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts
from tests.fakes.dashboards import FakeDashboards


def alert_row():
    now = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
    return {
        "id": 9, "rule_id": "HVAC_HIGH_TEMP", "detection_method": "threshold",
        "severity": "critical", "status": "open", "title": "High temperature",
        "summary": "Fixture alert", "first_ts": now, "last_ts": now, "detected_ts": now,
        "incident_id": None, "asset_id": 1, "asset_name": "AHU-1", "system": "HVAC", "zone": "North",
    }


class DashboardAlertListAPITests(unittest.TestCase):
    def client_for(self, get_alert_page):
        app = FastAPI()
        app.include_router(frontend_api.create_router(FakeAlerts(alert_page=get_alert_page), FakeDashboards()))
        return TestClient(app)

    def test_list_delegates_validated_filters_and_preserves_response(self):
        calls = []
        def get_page(*args):
            calls.append(args)
            return 3, [alert_row()]
        response = self.client_for(get_page).get("/alerts", params={
            "limit": 1, "offset": 2, "severity": "CRITICAL", "system_type": "HVAC", "status": "OPEN",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [(1, 2, "critical", "HVAC", "open", None)])
        self.assertEqual(response.json()["count"], 3)
        self.assertEqual(response.json()["items"][0]["severity"], "CRITICAL")
        self.assertEqual(response.json()["items"][0]["system_type"], "HVAC")

    def test_unknown_building_preserves_400_response(self):
        response = self.client_for(lambda *_args: None).get("/alerts", params={"building": "missing"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Unknown building_code: missing."})

    def test_database_unavailable_returns_503(self):
        def unavailable(*_args):
            raise DatabaseUnavailable("offline")
        response = self.client_for(unavailable).get("/alerts")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


if __name__ == "__main__":
    unittest.main()
