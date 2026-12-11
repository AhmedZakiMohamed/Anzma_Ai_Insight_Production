"""Dashboard routes must pass authorization to the Dashboards box."""
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import frontend_api
from tests.fakes.alerts import FakeAlerts
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.boxes.dashboards.api import dashboards_box
from app.boxes.identity.api import identity_box


class DashboardScopeIsolationTests(unittest.TestCase):
    def _client(self, authorization):
        app = FastAPI()

        @app.middleware("http")
        async def attach_authorization(request: Request, call_next):
            request.state.authorization = authorization
            return await call_next(request)

        app.include_router(frontend_api.create_router(FakeAlerts(), dashboards_box(None, None, identity_box(False, None))))
        return TestClient(app)

    def test_overview_passes_only_authorized_building_and_system_to_database_api(self):
        authorization = Authorization(51, "cctv@example.test", frozenset({"dashboard.view"}),
                                      (Scope(11, "CCTV"),))
        client = self._client(authorization)
        expected = {"systems": [{"type": "CCTV", "assets": 1}], "kpis": [], "incident_bars": []}
        with patch("app.boxes.dashboards.impl.box.database_api.get_building_id", return_value=11), \
             patch("app.boxes.dashboards.impl.box.database_api.get_dashboard_overview", return_value=expected) as read:
            response = client.get("/dashboard/overview?building=BLD-A&system_type=CCTV")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        read.assert_called_once_with(24, "CCTV", "BLD-A", allowed_systems=("CCTV",))

    def test_overview_rejects_out_of_scope_pair_before_fetching_aggregates(self):
        authorization = Authorization(51, "cctv@example.test", frozenset({"dashboard.view"}),
                                      (Scope(11, "CCTV"),))
        client = self._client(authorization)
        with patch("app.boxes.dashboards.impl.box.database_api.get_building_id", return_value=12), \
             patch("app.boxes.dashboards.impl.box.database_api.get_dashboard_overview") as read:
            response = client.get("/dashboard/overview?building=BLD-B&system_type=CCTV")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "DASHBOARD_SCOPE_DENIED")
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
