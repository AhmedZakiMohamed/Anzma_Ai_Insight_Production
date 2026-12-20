import unittest

from fastapi import HTTPException

from app.api.dashboard_builder_api import (
    DashboardLayout, _available_widgets, _validate_layout, WIDGETS,
)
from app.boxes.identity.impl.rbac import Authorization, Scope, route_permission


class FakeCursor:
    def __init__(self):
        self.one = None
        self.many = []

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split()).lower()
        if "select building_id, building_code from buildings" in normalized:
            self.many = [{"building_id": 7, "building_code": "MAIN-TOWER"}]
        elif "select code from system_types" in normalized:
            self.one = {"code": params[0]} if params[0] in {"HVAC", "NETWORKING"} else None
        elif "select building_id from buildings" in normalized:
            self.one = {"building_id": 7} if params[0] == "MAIN-TOWER" else None
        else:
            raise AssertionError(f"Unexpected SQL in unit test: {sql}")

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.many


class DashboardBuilderTests(unittest.TestCase):
    def setUp(self):
        self.cur = FakeCursor()
        self.authz = Authorization(
            user_id=12, email="operator@example.test",
            permissions=frozenset({"dashboard.view", "dashboard.customize", "alerts.view"}),
            scopes=(Scope(7, "HVAC"),),
        )

    def layout(self, *widgets):
        return DashboardLayout.model_validate({"version": 1, "theme": "dark", "widgets": list(widgets)})

    @staticmethod
    def widget(widget_id="overview", **kwargs):
        values = {"widget_id": widget_id, "x": 0, "y": 0, "w": 6, "h": 4, "config": {}}
        values.update(kwargs)
        return values

    def test_catalog_is_filtered_by_permission_and_has_authorized_scope(self):
        widgets = _available_widgets(self.cur, self.authz)
        ids = {item["widget_id"] for item in widgets}
        self.assertEqual(ids, {"overview", "trends", "alerts"})
        self.assertEqual(widgets[0]["scopes"], [
            {"building_id": 7, "building_code": "MAIN-TOWER", "system_type": "HVAC"}
        ])
        without_scope = Authorization(12, "operator@example.test", self.authz.permissions, ())
        self.assertEqual(_available_widgets(self.cur, without_scope), [])

    def test_analytics_widgets_require_a_supported_system_scope(self):
        hvac_only = Authorization(12, "operator@example.test",
                                  frozenset({"chat.use", "analytics.run"}),
                                  (Scope(7, "HVAC"),))
        self.assertEqual(_available_widgets(self.cur, hvac_only), [])
        eligible = Authorization(12, "operator@example.test",
                                 frozenset({"chat.use", "analytics.run"}),
                                 (Scope(7, "CCTV"),))
        self.assertEqual({item["widget_id"] for item in _available_widgets(self.cur, eligible)},
                         {"chat", "analytics"})

    def test_valid_layout_and_supported_theme(self):
        result = _validate_layout(self.cur, self.layout(self.widget(),
            self.widget("alerts", x=6, config={"building_code": "MAIN-TOWER", "system_type": "HVAC", "hours": 24})),
            self.authz)
        self.assertEqual(result["theme"], "dark")
        self.assertEqual(result["widgets"][1]["config"]["system_type"], "HVAC")

    def test_unknown_or_unpermitted_widget_rejected(self):
        for widget_id, status in (("invented", 422), ("equipment_health", 403)):
            with self.subTest(widget_id=widget_id), self.assertRaises(HTTPException) as raised:
                _validate_layout(self.cur, self.layout(self.widget(widget_id)), self.authz)
            self.assertEqual(raised.exception.status_code, status)

    def test_duplicate_overlap_and_out_of_grid_are_rejected(self):
        cases = (
            (self.widget(), self.widget("overview", x=6)),
            (self.widget(), self.widget("alerts", x=4)),
            (self.widget(x=8, w=5),),
        )
        for widgets in cases:
            with self.subTest(widgets=widgets), self.assertRaises(HTTPException) as raised:
                _validate_layout(self.cur, self.layout(*widgets), self.authz)
            self.assertEqual(raised.exception.status_code, 422)

    def test_scope_and_settings_are_server_validated(self):
        cases = (
            self.widget(config={"building_code": "OTHER"}),
            self.widget(config={"system_type": "NETWORKING"}),
            self.widget(config={"arbitrary_sql": "SELECT 1"}),
            self.widget(config={"hours": 7}),
            self.widget(config={"hours": []}),
        )
        expected = (422, 403, 422, 422, 422)
        for widget, status in zip(cases, expected):
            with self.subTest(widget=widget), self.assertRaises(HTTPException) as raised:
                _validate_layout(self.cur, self.layout(widget), self.authz)
            self.assertEqual(raised.exception.status_code, status)

    def test_invalid_root_fields_and_theme_are_rejected(self):
        with self.assertRaises(Exception):
            DashboardLayout.model_validate({"version": 1, "theme": "neon", "widgets": []})
        with self.assertRaises(Exception):
            DashboardLayout.model_validate({"version": 1, "theme": "system", "widgets": [], "script": "x"})

    def test_routes_are_registered_with_existing_rbac_permissions(self):
        self.assertEqual(route_permission("GET", "/api/v1/dashboard/widgets"), None)
        self.assertEqual(route_permission("GET", "/api/v1/dashboard/layout"), None)
        self.assertEqual(route_permission("PUT", "/api/v1/dashboard/layout"), "dashboard.customize")
        self.assertEqual(route_permission("POST", "/api/v1/dashboard/layout/restore-default"),
                         "dashboard.customize")
        self.assertEqual(route_permission("PUT", "/api/v1/dashboard/layout/default/4"), "roles.manage")

    def test_multiple_dashboard_routes_are_registered_with_the_right_permissions(self):
        base = "/api/v1/dashboard/dashboards"
        for path in (base, f"{base}/7"):                       # reading one's own dashboards: signed-in user only
            self.assertIsNone(route_permission("GET", path))
        writes = [("POST", base), ("PATCH", f"{base}/7"), ("DELETE", f"{base}/7"), ("PUT", f"{base}/7/layout"),
                  ("POST", f"{base}/7/default"), ("POST", f"{base}/7/reset")]
        for method, path in writes:
            self.assertEqual(route_permission(method, path), "dashboard.customize", (method, path))
        for method, path in (("DELETE", base), ("GET", f"{base}/x"), ("PUT", f"{base}/7"), ("POST", f"{base}/7/other"),
                             ("GET", f"{base}/7/layout")):    # anything else stays unmapped (fail closed)
            self.assertNotIn(route_permission(method, path), ("dashboard.customize", None), (method, path))

    def test_dashboard_request_models_are_strict(self):
        from app.api.dashboard_builder_api import DashboardCreate, DashboardUpdate
        self.assertEqual(DashboardCreate(name="Ops").copy_from, None)
        for bad in ({"name": ""}, {"name": "x" * 81}, {"name": "ok", "copy_from": 0}, {"name": "ok", "extra": 1},
                    {"name": "ok", "description": "d" * 201}):
            with self.assertRaises(Exception):
                DashboardCreate.model_validate(bad)
        self.assertEqual(DashboardUpdate.model_validate({"description": None}).model_fields_set, {"description"})
        with self.assertRaises(Exception):
            DashboardUpdate.model_validate({"unknown": 1})


if __name__ == "__main__":
    unittest.main()
