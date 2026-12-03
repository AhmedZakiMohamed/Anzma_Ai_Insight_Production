"""Prevent dashboard aggregates from disclosing out-of-scope systems/buildings."""
from contextlib import contextmanager
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import frontend_api
from app.domain.rbac import Authorization, Scope


class _Result:
    def __init__(self, row=None, rows=None):
        self.row = row or {}
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self):
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        if "SELECT count(*) FILTER (WHERE i.status" in sql:
            return _Result({"open_n": 1, "crit_n": 0})
        return _Result(rows=[])


class DashboardScopeIsolationTests(unittest.TestCase):
    def test_overview_hides_unauthorized_system_tiles_and_scopes_incident_aggregates(self):
        conn = _Connection()

        @contextmanager
        def open_ro():
            yield conn

        app = FastAPI()
        scoped = Authorization(51, "cctv@example.test", frozenset({"dashboard.view"}),
                               (Scope(11, "CCTV"),))

        @app.middleware("http")
        async def attach_authorization(request: Request, call_next):
            request.state.authorization = scoped
            return await call_next(request)

        app.include_router(frontend_api.create_router(open_ro))
        kpis = {
            "monitored_assets": {"value": 1},
            "healthy_assets_pct": {"value": 100, "status_counts":
                                   {"normal": 1, "warning": 0, "critical": 0, "no_data": 0, "unknown": 0}},
            "alerts_raised": {"value": 0}, "critical_alerts": {"value": 0},
            "alert_rate_per_hour": {"value": 0}, "avg_zone_temp": {"value": None},
            "avg_packet_loss": {"value": None}, "heartbeat_compliance":
            {"value": 100, "received": 1, "expected": 1},
        }
        counts = {"normal": 1, "warning": 0, "critical": 0, "no_data": 0, "unknown": 0}
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        end = datetime(2026, 11, 2, tzinfo=timezone.utc)
        with patch.object(frontend_api, "_window", return_value=(start, end, end)), \
             patch.object(frontend_api, "_building_id", return_value=11), \
             patch.object(frontend_api.core, "_monitored_assets", return_value=1) as monitored, \
             patch.object(frontend_api.core, "_asset_status_counts", return_value=counts), \
             patch.object(frontend_api.core, "get_dashboard_summary", return_value={"kpis": kpis}):
            response = TestClient(app).get(
                "/dashboard/overview?building=BLDG-A&system_type=CCTV")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([tile["type"] for tile in body["systems"]], ["CCTV"])
        self.assertEqual(monitored.call_count, 1)
        aggregate_sql = next(sql for sql, _ in conn.queries if "SELECT count(*) FILTER (WHERE i.status" in sql)
        aggregate_params = next(params for sql, params in conn.queries
                                if "SELECT count(*) FILTER (WHERE i.status" in sql)
        self.assertIn("%(system)s::text IS NULL OR EXISTS", aggregate_sql)
        self.assertIn("%(system)s::text IS NULL OR NOT EXISTS", aggregate_sql)
        self.assertEqual(aggregate_params, {"building": 11, "system": "CCTV"})
        bars_sql = next(sql for sql, _ in conn.queries if "GROUP BY a.asset_id" in sql)
        self.assertIn("aloc.building_id = %(building)s", bars_sql)
        self.assertIn("xs.code<>%(system)s", bars_sql)


if __name__ == "__main__":
    unittest.main()
