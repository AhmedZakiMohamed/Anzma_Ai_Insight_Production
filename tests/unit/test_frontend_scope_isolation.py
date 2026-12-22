"""Dashboard routes must pass authorization to the Dashboards box."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import psycopg

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import frontend_api
from tests.fakes import wire_shapes
from tests.fakes.alerts import FakeAlerts
from app.boxes.identity.impl.rbac import Authorization, Scope
from app.boxes.dashboards.api import dashboards_box
from app.boxes.identity.api import identity_box
from app.boxes.db import api as database_api
from app.boxes.db.impl import dashboard_core


class DashboardScopeIsolationTests(unittest.TestCase):
    def _client(self, authorization):
        app = FastAPI()

        @app.middleware("http")
        async def attach_authorization(request: Request, call_next):
            request.state.authorization = authorization
            return await call_next(request)

        app.include_router(frontend_api.create_router(FakeAlerts(), dashboards_box(None, None, identity_box(False, None), None)))
        return TestClient(app)

    def test_overview_passes_only_authorized_building_and_system_to_database_api(self):
        authorization = Authorization(51, "cctv@example.test", frozenset({"dashboard.view"}),
                                      (Scope(11, "CCTV"),))
        client = self._client(authorization)
        expected = dict(wire_shapes.OVERVIEW, systems=[{"type": "CCTV", "status": "OK", "assets": 1, "ok": 1, "warning": 0, "critical": 0,
                                                         "no_data": 0, "unknown": 0}])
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

    def test_overview_keeps_every_permitted_system_tile_when_system_type_is_given(self):
        authorization = Authorization(51, "two@example.test", frozenset({"dashboard.view"}),
                                      (Scope(11, "HVAC"), Scope(11, "ACCESS_CONTROL")))
        client = self._client(authorization)
        with patch("app.boxes.dashboards.impl.box.database_api.get_building_id", return_value=11),              patch("app.boxes.dashboards.impl.box.database_api.get_dashboard_overview", return_value=wire_shapes.OVERVIEW) as read:
            self.assertEqual(client.get("/dashboard/overview?building=BLD-A&system_type=HVAC").status_code, 200)
        read.assert_called_once_with(24, "HVAC", "BLD-A", allowed_systems=("HVAC", "ACCESS_CONTROL"))

    def test_overview_database_failure_is_503_with_the_fixed_text_and_no_driver_text(self):   # G-9
        client = self._client(None)
        with patch.object(dashboard_core, "open_readonly",
                          side_effect=psycopg.OperationalError("password=hunter2 host=10.0.0.5")):
            response = client.get("/dashboard/overview")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database unavailable"})


class _Rows:
    def __init__(self, row=None, rows=None):
        self.row, self.rows = row, rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self):
        self.queries = []

    def close(self):
        pass

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        return _Rows({"open_n": 1, "crit_n": 0, "n": 0})


class IncidentIsolationQueryTests(unittest.TestCase):
    """M1: a scoped caller counts an incident only if none of its alerts lie outside the caller's systems or building."""

    KPIS = {key: {"value": 0} for key in ("monitored_assets", "alerts_raised", "critical_alerts", "alert_rate_per_hour",
                                          "avg_zone_temp", "avg_packet_loss")}
    KPIS.update(healthy_assets_pct={"value": 0, "status_counts": dict(normal=0, warning=0, critical=0, no_data=0, unknown=0)},
                heartbeat_compliance={"value": 0, "received": 0, "expected": 0})

    def _run(self, **kw):
        conn, last = _Conn(), datetime(2026, 11, 2, tzinfo=timezone.utc)
        self.conn = conn
        counts = dict(normal=0, warning=0, critical=0, no_data=0, unknown=0)
        with patch.object(dashboard_core, "open_readonly", return_value=conn),              patch.object(dashboard_core, "_data_extent", return_value=(last, last)),              patch.object(dashboard_core, "_monitored_assets", return_value=1),              patch.object(dashboard_core, "_asset_status_counts", return_value=counts),              patch.object(dashboard_core, "get_dashboard_summary", return_value={"kpis": self.KPIS}),              patch("app.boxes.db.impl.stored_reads._dashboard_building_id", return_value=11):
            database_api.get_dashboard_overview(24, kw.get("system"), "BLD-A", allowed_systems=kw.get("allowed"))
        card = next(q for q in conn.queries if "crit_n" in q[0])
        bars = next(q for q in conn.queries if "GROUP BY a.asset_id" in q[0])
        return card, bars

    def test_scoped_caller_gets_the_not_exists_clauses_and_the_allowed_systems(self):
        for sql, params in self._run(system="CCTV", allowed=("CCTV", "HVAC")):
            self.assertIn("xs.code<>ALL(%(allowed_systems)s::text[])", sql)
            self.assertIn("xl.building_id<>%(building)s", sql)
            self.assertEqual(params["allowed_systems"], ["CCTV"])      # narrowed to the requested system, like Ahmed's code
            self.assertEqual(params["building"], 11)

    def test_unscoped_caller_passes_no_allowed_systems_so_every_clause_is_skipped(self):
        for sql, params in self._run(system="CCTV", allowed=None):
            self.assertIsNone(params["allowed_systems"])

    def _open_critical_query(self, **kw):
        self._run(**kw)
        return next(q for q in self.conn.queries if "FROM alerts al JOIN assets a" in q[0] and "count(*)" in q[0])

    def test_open_critical_alerts_card_reads_alert_records_with_the_shared_filter_and_the_callers_scope(self):
        sql, params = self._open_critical_query(system="CCTV", allowed=("CCTV", "HVAC"))
        self.assertIn("al.status = ANY(%(statuses)s::text[])", sql)                    # alerts table, shared Alerts-list filter
        self.assertNotIn("event_records", sql)
        self.assertEqual((params["sev"], params["statuses"]), ("critical", ["open", "acknowledged"]))
        self.assertEqual((params["sys"], params["building"]), ("CCTV", 11))
        self.assertEqual(params["allowed_systems"], ["CCTV", "HVAC"])
        self.assertNotIn("since", [k for k, v in params.items() if v is not None])     # a state count: no time window
        self.assertNotIn("until", [k for k, v in params.items() if v is not None])

    def test_open_critical_alerts_card_for_an_unscoped_caller_has_no_system_restriction(self):
        _, params = self._open_critical_query()
        self.assertIsNone(params["allowed_systems"])
        self.assertIsNone(params["sys"])


if __name__ == "__main__":
    unittest.main()
