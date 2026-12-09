"""Step 3c: the scope pair check tests what each handler's SQL really filters; 503s never echo DB text."""
import unittest
from unittest import mock

from test_rbac_unmapped_unknown_building import _Cursor, _call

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
    def test_503_does_not_echo_database_error_text(self):
        from app import main
        from app.adapters.database import db_adapter as da

        def leak(*_args, **_kwargs):
            raise da.DatabaseUnavailable("connection failed password=hunter2")

        urls = ("/api/v1/freshness", "/dashboard/filters", "/dashboard/summary", "/alerts", "/api/v1/sources/liveness")
        with mock.patch.object(_Cursor, "fetchone", side_effect=leak), \
             mock.patch.object(main.database_api, "get_dashboard_filter_options", side_effect=leak), \
             mock.patch.object(main.database_api, "get_dashboard_summary", side_effect=leak):
            for url in urls:
                response, _ = _call("GET", url, [("*", None, None)])
                self.assertEqual(response.status_code, 503, url)
                self.assertNotIn("hunter2", response.text, url)


if __name__ == "__main__":
    unittest.main()
