import unittest

from fastapi import HTTPException

from app.api.dashboard_builder_api import (
    DashboardLayout, SINGLE_INSTANCE, WIDGETS, _as_v2, _available_widgets, _needs_v2, _refuse_lossy_v1_save,
    _validate_layout, _visible_filters,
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
                  ("POST", f"{base}/7/reset")]
        for method, path in writes:
            self.assertEqual(route_permission(method, path), "dashboard.customize", (method, path))
        # Phase 3: choosing one's own default is not customizing (a viewer of a shared dashboard may do it; the handler
        # asks for dashboard.customize again when the dashboard is the caller's own). Sharing needs dashboard.share.
        self.assertIsNone(route_permission("POST", f"{base}/7/default"))
        for method, path in (("GET", f"{base}/share-targets"), ("GET", f"{base}/7/grants"), ("PUT", f"{base}/7/grants")):
            self.assertEqual(route_permission(method, path), "dashboard.share", (method, path))
        for method, path in (("POST", f"{base}/7/grants"), ("DELETE", f"{base}/7/grants"), ("PATCH", f"{base}/7/grants")):
            self.assertNotIn(route_permission(method, path), ("dashboard.share", "dashboard.customize", None), (method, path))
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


class LayoutVersion2Tests(DashboardBuilderTests):
    """Phase 2: widget instance ids, repeated widgets, titles and dashboard filters (layout version 2)."""

    def v2(self, *widgets, filters=None):
        body = {"version": 2, "theme": "system", "widgets": list(widgets)}
        if filters is not None:
            body["filters"] = filters
        return DashboardLayout.model_validate(body)

    def inst(self, instance_id, widget_id="alerts", **kwargs):
        return self.widget(widget_id, instance_id=instance_id, **kwargs)

    def rejected(self, layout, status):
        with self.assertRaises(HTTPException) as raised:
            _validate_layout(self.cur, layout, self.authz)
        self.assertEqual(raised.exception.status_code, status)

    def test_the_same_widget_type_can_repeat_with_different_settings(self):
        result = _validate_layout(self.cur, self.v2(
            self.inst("a1", x=0, config={"building_code": "MAIN-TOWER", "system_type": "HVAC", "hours": 6}),
            self.inst("a2", x=6, config={"building_code": "MAIN-TOWER", "system_type": "hvac", "title": "  HVAC alerts  "}),
            self.inst("a3", y=4)), self.authz)
        self.assertEqual([w["instance_id"] for w in result["widgets"]], ["a1", "a2", "a3"])
        self.assertEqual(result["widgets"][1]["config"],
                         {"building_code": "MAIN-TOWER", "system_type": "HVAC", "title": "HVAC alerts"})
        self.assertEqual(result["filters"], {})

    def test_every_instance_needs_a_valid_unique_id(self):
        self.rejected(self.v2(self.widget("alerts")), 422)                                   # missing
        self.rejected(self.v2(self.inst("bad id!")), 422)                                    # characters
        with self.assertRaises(Exception):                                                   # too long (the model refuses it)
            self.v2(self.inst("x" * 65))
        self.rejected(self.v2(self.inst("a"), self.inst("a", x=6)), 422)                     # duplicate

    def test_overview_and_assistant_cannot_repeat(self):
        self.assertEqual(SINGLE_INSTANCE, {"overview", "chat"})
        self.rejected(self.v2(self.inst("o1", "overview"), self.inst("o2", "overview", x=6)), 422)

    def test_each_instance_is_checked_against_permission_and_scope(self):
        self.rejected(self.v2(self.inst("a1"), self.inst("e1", "equipment_health", x=6)), 403)
        self.rejected(self.v2(self.inst("a1"), self.inst("a2", x=6, config={"building_code": "OTHER"})), 422)
        self.rejected(self.v2(self.inst("a1"), self.inst("a2", x=6, config={"system_type": "NETWORKING"})), 403)
        self.rejected(self.v2(self.inst("a1"), self.inst("a2", x=6, config={"building_code": "MAIN-TOWER", "system_type": "NETWORKING"})), 403)

    def test_instances_still_may_not_overlap_or_leave_the_grid(self):
        self.rejected(self.v2(self.inst("a1"), self.inst("a2", x=3)), 422)
        self.rejected(self.v2(self.inst("a1", x=8, w=5)), 422)

    def test_titles_are_text_of_one_to_eighty_characters(self):
        for title in ("", "   ", "x" * 81, "two\nlines", 7, None):
            with self.subTest(title=title):
                self.rejected(self.v2(self.inst("a1", config={"title": title})), 422)
        ok = _validate_layout(self.cur, self.v2(self.inst("a1", config={"title": "x" * 80})), self.authz)
        self.assertEqual(len(ok["widgets"][0]["config"]["title"]), 80)

    def test_dashboard_filters_are_validated_canonicalized_and_scoped(self):
        ok = _validate_layout(self.cur, self.v2(self.inst("a1"), filters={
            "hours": 72, "building_code": "MAIN-TOWER", "system_type": "hvac"}), self.authz)
        self.assertEqual(ok["filters"], {"hours": 72, "building_code": "MAIN-TOWER", "system_type": "HVAC"})
        for filters, status in (({"hours": 7}, 422), ({"hours": True}, 422), ({"building_code": "OTHER"}, 422),
                                ({"system_type": "NOPE"}, 422), ({"system_type": "NETWORKING"}, 403)):
            with self.subTest(filters=filters):
                try:
                    layout = self.v2(self.inst("a1"), filters=filters)
                except Exception:
                    continue   # rejected by the model itself (strict types)
                self.rejected(layout, status)
        with self.assertRaises(Exception):
            self.v2(filters={"arbitrary": 1})

    def test_version_1_cannot_carry_version_2_content(self):
        self.rejected(self.layout(self.widget("alerts", instance_id="a1")), 422)
        self.rejected(self.layout(self.widget("alerts", config={"title": "T"})), 422)
        self.rejected(DashboardLayout.model_validate({"version": 1, "widgets": [], "filters": {}}), 422)

    def test_role_default_layouts_stay_version_1(self):
        with self.assertRaises(HTTPException) as raised:
            _validate_layout(self.cur, self.v2(self.inst("a1")), self.authz, role_default=True)
        self.assertEqual(raised.exception.status_code, 422)
        _validate_layout(self.cur, self.layout(self.widget()), self.authz, role_default=True)

    def test_a_version_1_layout_reads_as_version_2_without_changing_content(self):
        v1 = {"version": 1, "theme": "dark", "widgets": [self.widget("alerts", config={"hours": 6})]}
        up = _as_v2(v1)
        self.assertEqual(up["version"], 2)
        self.assertEqual(up["widgets"], [{**v1["widgets"][0], "instance_id": "alerts"}])
        self.assertEqual(up["filters"], {})

    def test_a_version_1_save_is_refused_when_it_would_drop_version_2_content(self):
        v1_save = self.layout(self.widget("alerts"))
        plain = _as_v2({"version": 1, "theme": "system", "widgets": [self.widget("alerts")]})
        _refuse_lossy_v1_save(v1_save, plain)                    # nothing version 2 specific: allowed
        _refuse_lossy_v1_save(v1_save, {"version": 1, "widgets": []})
        for stored in (
            {**plain, "widgets": plain["widgets"] + [{**plain["widgets"][0], "instance_id": "a2", "x": 6}]},
            {**plain, "filters": {"hours": 6}},
            {**plain, "widgets": [{**plain["widgets"][0], "config": {"title": "T"}}]},
            {**plain, "widgets": [{**plain["widgets"][0], "instance_id": "custom"}]},
        ):
            with self.subTest(stored=stored):
                self.assertTrue(_needs_v2(stored))
                with self.assertRaises(HTTPException) as raised:
                    _refuse_lossy_v1_save(v1_save, stored)
                self.assertEqual(raised.exception.status_code, 409)
        _refuse_lossy_v1_save(self.v2(self.inst("a1")), stored)  # a version 2 client may always save

    def test_saved_filters_outside_the_viewers_scope_are_dropped_on_read(self):
        kept = _visible_filters(self.cur, self.authz, {"hours": 6, "building_code": "MAIN-TOWER", "system_type": "HVAC"})
        self.assertEqual(kept, {"hours": 6, "building_code": "MAIN-TOWER", "system_type": "HVAC"})
        dropped = _visible_filters(self.cur, self.authz, {"hours": 6, "system_type": "NETWORKING"})
        self.assertEqual(dropped, {"hours": 6})


if __name__ == "__main__":
    unittest.main()
