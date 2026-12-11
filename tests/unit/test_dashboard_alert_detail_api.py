from __future__ import annotations

import unittest
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.database.db_adapter import DatabaseUnavailable
from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts
from tests.fakes.dashboards import FakeDashboards


class DashboardAlertDetailAPITests(unittest.TestCase):
    def client_for(self, get_alert_detail):
        app = FastAPI()
        app.include_router(frontend_api.create_router(FakeAlerts(alert_detail=get_alert_detail), FakeDashboards()))
        return TestClient(app)

    def test_detail_uses_database_api_and_preserves_response_shape(self):
        now = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)
        detail = {
            "id": 8, "rule_id": "HVAC_HIGH_TEMP", "detection_method": "threshold",
            "severity": "warning", "status": "open", "title": "High temperature",
            "summary": "Fixture alert", "first_ts": now, "last_ts": now, "detected_ts": now,
            "incident_id": None, "asset_id": 1, "asset_name": "AHU-1", "system": "HVAC",
            "zone": "North", "evidence": {"events": []}, "explanation": "Grounded",
            "explanation_source": "rules",
        }
        calls = []
        client = self.client_for(lambda alert_id: calls.append(alert_id) or detail)

        response = client.get("/alerts/8")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [8])
        self.assertEqual(response.json()["severity"], "WARNING")
        self.assertEqual(response.json()["system_type"], "HVAC")
        self.assertEqual(response.json()["evidence"], {"events": []})
        self.assertEqual(response.json()["explanation"], "Grounded")
        self.assertEqual(response.json()["explanation_source"], "rules")

    def test_missing_detail_returns_404(self):
        response = self.client_for(lambda _alert_id: None).get("/alerts/999")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Alert not found"})

    def test_database_unavailable_returns_503(self):
        def unavailable(_alert_id):
            raise DatabaseUnavailable("offline")

        response = self.client_for(unavailable).get("/alerts/8")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


if __name__ == "__main__":
    unittest.main()
