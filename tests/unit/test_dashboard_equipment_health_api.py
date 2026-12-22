from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import frontend_api
from app.boxes.dashboards.api import dashboards_box
from tests.fakes.alerts import FakeAlerts


class DashboardEquipmentHealthAPITests(unittest.TestCase):
    def test_route_calls_analytics_python_api_and_preserves_response_contract(self):
        start = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        last = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        analytics = SimpleNamespace(equipment_health=Mock(return_value={
            "start": start, "last": last, "items": [{
                "asset_id": 7, "name": "AHU-1", "system": "HVAC", "building": "North Building",
                "floor": 1, "zone": "North", "status": "OK", "reason": "No warning or critical events",
                "events": 2, "faults": 0, "warnings": 0, "criticals": 0,
                "active_criticals": 0, "last_seen": last,
            }],
        }))
        app = FastAPI()
        app.include_router(frontend_api.create_router(FakeAlerts(), dashboards_box(None, analytics, None, None)))
        client = TestClient(app)

        response = client.get("/dashboard/equipment-health", params={"hours": 24, "system_type": "HVAC"})

        self.assertEqual(response.status_code, 200)
        analytics.equipment_health.assert_called_once_with(
            24, system_code="HVAC", building_code=None, authorization=None)
        self.assertEqual(response.json(), {
            "window": {"from": "2026-12-02T12:00:00Z", "to": "2026-12-03T12:00:00Z", "hours": 24},
            "items": [{"asset_id": 7, "name": "AHU-1", "system_type": "HVAC", "building": "North Building",
                       "floor": 1, "zone": "North", "status": "OK", "reason": "No warning or critical events",
                       "events": 2, "faults": 0, "warnings": 0, "criticals": 0,
                       "active_criticals": 0, "last_seen": "2026-12-03T12:00:00Z"}],
        })


if __name__ == "__main__":
    unittest.main()
