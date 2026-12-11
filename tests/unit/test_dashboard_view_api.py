from __future__ import annotations

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts
from tests.fakes.dashboards import FakeDashboards


class DashboardViewAPITests(unittest.TestCase):
    def test_overview_and_trends_delegate_to_dashboards_box(self):
        overview = {"window": {"hours": 24}, "systems": [], "kpis": [], "incident_bars": []}
        trends = {"window": {"hours": 24}, "bucket_minutes": 15, "buckets": [],
                  "events_by_system": {}, "top_assets": {"labels": [], "values": []}}
        dashboards = FakeDashboards(overview=overview, trends=trends)
        app = FastAPI()
        app.include_router(frontend_api.create_router(FakeAlerts(), dashboards))
        client = TestClient(app)

        overview_response = client.get("/dashboard/overview", params={
            "hours": 24, "system_type": "NETWORK", "building": "BLDG-1"})
        trends_response = client.get("/dashboard/trends", params={
            "hours": 24, "system_type": "CCTV", "building": "BLDG-2"})

        self.assertEqual(overview_response.json(), overview)
        self.assertEqual(trends_response.json(), trends)
        self.assertEqual(dashboards.calls, [
            ("overview", (24,), {"system_code": "NETWORKING", "building_code": "BLDG-1", "authorization": None}),
            ("trends", (24,), {"system_code": "CCTV", "building_code": "BLDG-2", "authorization": None})])


if __name__ == "__main__":
    unittest.main()
