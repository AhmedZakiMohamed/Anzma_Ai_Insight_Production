from __future__ import annotations

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts
from tests.fakes import wire_shapes
from tests.fakes.dashboards import FakeDashboards


class DashboardViewAPITests(unittest.TestCase):
    def test_overview_and_trends_delegate_to_dashboards_box(self):
        overview = dict(wire_shapes.OVERVIEW)
        trends = dict(wire_shapes.TRENDS, bucket_minutes=15)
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
