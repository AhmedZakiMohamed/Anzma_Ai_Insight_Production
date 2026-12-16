"""Step 3c: the scope pair check tests what each handler's SQL really filters; 503s never echo DB text."""
import contextlib
import os
import unittest
from unittest import mock

from test_rbac_unmapped_unknown_building import _Cursor, _call
from app.boxes.identity.impl import rbac

LIVENESS = "/api/v1/sources/liveness"
MIXED = [("sources.view", 7, None), ("sources.view", None, "HVAC")]  # all systems in B7 + HVAC in every building


class LivenessMixedScopeTests(unittest.TestCase):
    def status(self, query, grants=MIXED):
        return _call("GET", LIVENESS + query, grants)[0].status_code

    def test_mixed_user_cannot_use_system_type_to_pass_liveness(self):
        self.assertEqual(self.status("?system_type=HVAC"), 403)
        self.assertEqual(self.status("?building=KNOWN&system_type=HVAC"), 403)  # KNOWN is B8
        self.assertEqual(self.status(""), 403)
        self.assertEqual(self.status("?building=KNOWN"), 403)

    def test_mixed_user_may_read_the_building_with_all_systems(self):
        self.assertNotEqual(self.status("?building=OWN"), 403)  # OWN is B7

    def test_hvac_only_user_is_still_denied(self):
        for query in ("", "?system_type=HVAC", "?building=OWN&system_type=HVAC"):
            self.assertEqual(self.status(query, [("sources.view", None, "HVAC")]), 403, query)

    def test_unrestricted_user_is_unchanged(self):
        self.assertEqual(self.status("?system_type=HVAC", [("sources.view", None, None)]), 200)


class DatabaseErrorTextTests(unittest.TestCase):
    def setUp(self):
        # These tests simulate a database outage and must not depend on the developer's .env: without PGPASSWORD the
        # DB box raises MissingSecret (a 500) unless the environment is local (G-186, found on a clean checkout).
        patcher = mock.patch.dict(os.environ, {"ANZMA_ENVIRONMENT": "local"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_503_does_not_echo_database_error_text(self):
        from app import main
        from app.boxes.db import api as da

        def leak(*_args, **_kwargs):
            raise da.DbUnavailable("connection failed password=hunter2")

        urls = ("/api/v1/freshness", "/dashboard/filters", "/dashboard/summary", "/alerts", "/api/v1/sources/liveness")
        with mock.patch.object(_Cursor, "fetchone", side_effect=leak), \
             mock.patch.object(da, "get_dashboard_filter_options", side_effect=leak), \
             mock.patch.object(da, "get_dashboard_summary", side_effect=leak):
            for url in urls:
                response, _ = _call("GET", url, [("*", None, None)])
                self.assertEqual(response.status_code, 503, url)
                self.assertNotIn("hunter2", response.text, url)

    def test_503_does_not_echo_driver_text_on_dashboard_and_incident_routes(self):
        self._check_503(("/dashboard/overview", "/dashboard/trends", "/incidents",
                         "/incidents/1", "/incidents/1/evidence", "/alerts/1"))

    def test_equipment_health_503_on_raw_driver_error(self):
        self._check_503(("/dashboard/equipment-health",))

    def _check_503(self, urls, cursor_leak=True):
        import psycopg
        from app import main

        def leak(*_args, **_kwargs):
            raise psycopg.OperationalError("connection failed password=hunter2")

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(psycopg, "connect", side_effect=leak))
            stack.enter_context(mock.patch.object(main.container.alerts.db, "connection", side_effect=leak))  # the incident routes (Alerts box)
            stack.enter_context(mock.patch.object(rbac, "resource_identifier", return_value=None))  # skip record scope
            if cursor_leak:  # alert detail reads through da.connect, which _call fakes
                stack.enter_context(mock.patch.object(_Cursor, "fetchone", side_effect=leak))
            for url in urls:
                response, _ = _call("GET", url, [("*", None, None)])
                self.assertEqual(response.status_code, 503, url)
                self.assertNotIn("hunter2", response.text, url)


if __name__ == "__main__":
    unittest.main()
