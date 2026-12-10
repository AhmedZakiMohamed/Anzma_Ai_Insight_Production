from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts


class DashboardViewAPITests(unittest.TestCase):
    def test_overview_and_trends_delegate_to_analytics_python_api(self):
        overview = {"window": {"hours": 24}, "systems": [], "kpis": [], "incident_bars": []}
        trends = {"window": {"hours": 24}, "bucket_minutes": 15, "buckets": [],
                  "events_by_system": {}, "top_assets": {"labels": [], "values": []}}
        analytics = SimpleNamespace(dashboard_overview=Mock(return_value=overview),
                                    dashboard_trends=Mock(return_value=trends))
        app = FastAPI()
        app.include_router(frontend_api.create_router(FakeAlerts(), analytics_use_case=analytics))
        client = TestClient(app)

        overview_response = client.get("/dashboard/overview", params={
            "hours": 24, "system_type": "NETWORK", "building": "BLDG-1"})
        trends_response = client.get("/dashboard/trends", params={
            "hours": 24, "system_type": "CCTV", "building": "BLDG-2"})

        self.assertEqual(overview_response.json(), overview)
        self.assertEqual(trends_response.json(), trends)
        analytics.dashboard_overview.assert_called_once_with(
            24, system_code="NETWORKING", building_code="BLDG-1", authorization=None)
        analytics.dashboard_trends.assert_called_once_with(
            24, system_code="CCTV", building_code="BLDG-2", authorization=None)


if __name__ == "__main__":
    unittest.main()
