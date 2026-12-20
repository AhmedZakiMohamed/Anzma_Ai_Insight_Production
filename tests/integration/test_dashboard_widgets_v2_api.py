"""PostgreSQL-backed checks for Phase 2 (independent widget customization, layout version 2, migration 029).

Same opt-in as test_dashboard_builder_api.py: the isolated Compose API container with ANZMA_DASHBOARD_TEST_DATABASE=1,
PGHOST=db and PGDATABASE=anzma_dashboard_builder_test. Reuses that module's fixture (users, role, scope, client helpers)."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

import psycopg2

from app.boxes.identity.impl.rbac import Authorization, Scope
from tests.integration import test_dashboard_builder_api as base


@unittest.skipUnless(base.ENABLED, "requires the named isolated dashboard-builder PostgreSQL database")
class IndependentWidgetsPostgresTests(base.MultipleDashboardsPostgresTests):
    MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "029_dashboard_layout_v2.sql"

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def w(self, instance_id, widget_id="alerts", x=0, y=0, w=6, h=4, **config):
        return {"widget_id": widget_id, "instance_id": instance_id, "x": x, "y": y, "w": w, "h": h, "config": config}

    @staticmethod
    def v2(*widgets, filters=None, theme="system"):
        out = {"version": 2, "theme": theme, "widgets": list(widgets)}
        if filters is not None:
            out["filters"] = filters
        return out

    def stored(self, dashboard_id):
        return self.db_rows("SELECT layout_json, schema_version FROM dashboards WHERE dashboard_id=%s", dashboard_id)[0]

    def put_v1_row(self, name, layout, owner_index=0, default=False):
        """A dashboard exactly as migration 028 / Phase 1 stored it: version 1, schema_version 1, no instance ids."""
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO dashboards(owner_user_id, name, is_default, layout_json, schema_version)
                            VALUES (%s,%s,%s,%s::jsonb,1) RETURNING dashboard_id""",
                        (self.user_ids[owner_index], name, default, json.dumps(layout)))
            row = cur.fetchone()
        self.conn.commit()
        return row["dashboard_id"]

    # ---- repeated widgets ------------------------------------------------------------------------------------------------
    def test_the_same_widget_type_repeats_with_its_own_settings_and_survives_a_reload(self):
        d = self.create("Many alerts")
        a = self.w("alerts-hvac", x=0, building_code=self.building_code, system_type="HVAC", hours=6, title="HVAC, 6 h")
        b = self.w("alerts-all", x=6, title="Everything")
        c = self.w("alerts-3", y=4, hours=48)
        saved = self.save(d, self.v2(a, b, c, filters={"hours": 72}))
        self.assertEqual(saved["layout"]["version"], 2)
        again = self.api("get", f"/dashboards/{d}").json()["layout"]
        self.assertEqual([x["instance_id"] for x in again["widgets"]], ["alerts-hvac", "alerts-all", "alerts-3"])
        self.assertEqual(again["widgets"][0]["config"],
                         {"building_code": self.building_code, "system_type": "HVAC", "hours": 6, "title": "HVAC, 6 h"})
        self.assertEqual(again["widgets"][1]["config"], {"title": "Everything"})
        self.assertEqual(again["widgets"][2]["config"], {"hours": 48})
        self.assertEqual(again["filters"], {"hours": 72})
        row = self.stored(d)
        self.assertEqual(row["schema_version"], 2)
        self.assertEqual(row["layout_json"]["version"], 2)

    def test_each_dashboard_keeps_its_own_instances_titles_and_filters(self):
        one, two = self.create("One"), self.create("Two")
        self.save(one, self.v2(self.w("a", title="First"), self.w("b", x=6, hours=6), filters={"hours": 6}))
        self.save(two, self.v2(self.w("a", hours=168, title="Second"), filters={"hours": 168}))
        before_two = self.stored(two)
        self.save(one, self.v2(self.w("a", title="Renamed"), filters={"hours": 12}))
        self.assertEqual(self.stored(two), before_two)                      # editing One never touches Two
        layout = self.api("get", f"/dashboards/{two}").json()["layout"]
        self.assertEqual((layout["widgets"][0]["config"], layout["filters"]), ({"hours": 168, "title": "Second"}, {"hours": 168}))

    def test_validation_of_instances_overview_assistant_and_titles(self):
        d = self.create("Rules")
        bad = {
            "missing id": self.v2({"widget_id": "alerts", "x": 0, "y": 0, "w": 6, "h": 4, "config": {}}),
            "bad characters": self.v2(self.w("no spaces")),
            "duplicate id": self.v2(self.w("a"), self.w("a", x=6)),
            "overview twice": self.v2(self.w("o1", "overview"), self.w("o2", "overview", x=6)),
            "overlap": self.v2(self.w("a"), self.w("b", x=3)),
            "unknown key": self.v2(self.w("a", color="red")),
            "empty title": self.v2(self.w("a", title="  ")),
            "long title": self.v2(self.w("a", title="x" * 81)),
            "bad hours": self.v2(self.w("a", hours=7)),
            "bad filter hours": self.v2(self.w("a"), filters={"hours": 7}),
            "unknown filter key": self.v2(self.w("a"), filters={"color": "red"}),
        }
        before = self.stored(d)
        for label, layout in bad.items():
            with self.subTest(label):
                self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=layout).status_code, 422)
        self.assertEqual(self.stored(d), before)

    def test_every_instance_is_checked_for_permission_and_data_scope(self):
        d = self.create("Scoped")
        forbidden = {
            "no permission for the widget": self.v2(self.w("a"), self.w("e", "equipment_health", x=6)),
            "second instance outside the scope": self.v2(self.w("a"), self.w("b", x=6, system_type="NETWORKING")),
            "dashboard filter outside the scope": self.v2(self.w("a"), filters={"system_type": "NETWORKING"}),
        }
        if self.other_building:
            forbidden["other building"] = self.v2(self.w("a"), self.w("b", x=6, building_code=self.other_building,
                                                                     system_type="HVAC"))
            forbidden["other building filter"] = self.v2(self.w("a"), filters={"building_code": self.other_building})
        for label, layout in forbidden.items():
            with self.subTest(label):
                self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=layout).status_code, 403)
        self.as_user(0, permissions={"dashboard.view", "alerts.view"})
        self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=self.v2(self.w("a"))).status_code, 403)

    def test_a_viewer_who_lost_access_no_longer_sees_those_instances_or_filters(self):
        d = self.create("Shrinking access")
        self.save(d, self.v2(self.w("a", system_type="HVAC", building_code=self.building_code), self.w("b", x=6),
                             filters={"hours": 12, "system_type": "HVAC"}))
        self.authz = Authorization(self.user_ids[0], "x@example.test", frozenset({"dashboard.view", "dashboard.customize"}),
                                   (Scope(self.building_id, "HVAC"),))     # alerts.view removed
        layout = self.api("get", f"/dashboards/{d}").json()["layout"]
        self.assertEqual(layout["widgets"], [])
        self.assertEqual(layout["filters"], {"hours": 12, "system_type": "HVAC"})
        self.authz = Authorization(self.user_ids[0], "x@example.test", self.PERMS, (Scope(self.building_id, "CCTV"),))
        layout = self.api("get", f"/dashboards/{d}").json()["layout"]
        self.assertEqual(layout["filters"], {"hours": 12})                 # HVAC is outside the new scope: dropped on read
        self.assertEqual(self.stored(d)["layout_json"]["filters"], {"hours": 12, "system_type": "HVAC"})   # storage untouched

    # ---- version 1 compatibility -----------------------------------------------------------------------------------------
    def test_a_stored_version_1_dashboard_reads_as_version_2_with_identical_content(self):
        v1 = self.layout("overview", "alerts", theme="dark", config={"hours": 12})
        v1["widgets"][1]["config"] = {"hours": 6, "system_type": "HVAC", "building_code": self.building_code}
        d = self.put_v1_row("Old", v1, default=True)
        shown = self.api("get", f"/dashboards/{d}").json()["layout"]
        self.assertEqual(shown["version"], 2)
        self.assertEqual(shown["filters"], {})
        self.assertEqual([(x["widget_id"], x["instance_id"], x["x"], x["y"], x["w"], x["h"], x["config"]) for x in shown["widgets"]],
                         [(x["widget_id"], x["widget_id"], x["x"], x["y"], x["w"], x["h"], x["config"]) for x in v1["widgets"]])
        self.assertEqual(self.stored(d)["layout_json"], v1)                  # reading never rewrites storage
        legacy = self.api("get", "/layout").json()
        self.assertEqual((legacy["source"], legacy["layout"]["version"]), ("user", 2))

    def test_a_version_1_client_can_still_save_a_plain_dashboard_and_cannot_destroy_version_2_content(self):
        plain = self.put_v1_row("Plain", self.layout("overview", "alerts"), default=True)
        ok = self.api("put", f"/dashboards/{plain}/layout", json=self.layout("alerts", "trends"))
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual([x["instance_id"] for x in ok.json()["layout"]["widgets"]], ["alerts", "trends"])
        self.assertEqual(self.stored(plain)["schema_version"], 2)

        rich = self.create("Rich")
        self.save(rich, self.v2(self.w("a"), self.w("b", x=6), filters={"hours": 6}))
        before = self.stored(rich)
        for how, response in (
            ("dashboard route", self.api("put", f"/dashboards/{rich}/layout", json=self.layout("alerts"))),
        ):
            self.assertEqual(response.status_code, 409, how)
        self.assertEqual(self.stored(rich), before)                          # nothing was discarded
        # the same through the legacy route, which writes the default dashboard
        self.api("post", f"/dashboards/{rich}/default")
        self.assertEqual(self.api("put", "/layout", json=self.layout("alerts")).status_code, 409)
        self.assertEqual(self.stored(rich), before)
        # titles alone, and instance ids that differ from the type, are version 2 content too
        for rich_layout in (self.v2(self.w("alerts", title="Named")), self.v2(self.w("custom-id"))):
            self.save(rich, rich_layout)
            self.assertEqual(self.api("put", f"/dashboards/{rich}/layout", json=self.layout("alerts")).status_code, 409)
        # version 1 content cannot smuggle in version 2 fields
        smuggle = self.layout("alerts")
        smuggle["widgets"][0]["instance_id"] = "x"
        self.assertEqual(self.api("put", f"/dashboards/{rich}/layout", json=smuggle).status_code, 422)
        smuggle = self.layout("alerts")
        smuggle["filters"] = {"hours": 6}
        self.assertEqual(self.api("put", f"/dashboards/{rich}/layout", json=smuggle).status_code, 422)

    def test_legacy_routes_accept_version_2_and_create_the_first_dashboard_as_version_2(self):
        response = self.api("put", "/layout", json=self.v2(self.w("a", title="T"), self.w("b", x=6), filters={"hours": 24}))
        self.assertEqual(response.status_code, 200, response.text)
        body, by_name = self.listing()
        d = by_name["My dashboard"]["dashboard_id"]
        self.assertEqual(self.stored(d)["schema_version"], 2)
        self.assertEqual(len(self.api("get", "/layout").json()["layout"]["widgets"]), 2)

    # ---- duplicate, reset, role defaults ---------------------------------------------------------------------------------
    def test_duplicate_copies_instances_titles_and_filters_and_stays_independent(self):
        src = self.create("Source")
        self.save(src, self.v2(self.w("a", hours=6, title="Six"), self.w("b", x=6, title="Day"), filters={"hours": 48}))
        copy_id = self.create("Copy", copy_from=src)
        self.assertEqual(self.api("get", f"/dashboards/{copy_id}").json()["layout"],
                         self.api("get", f"/dashboards/{src}").json()["layout"])
        before = self.stored(src)
        self.save(copy_id, self.v2(self.w("only"), filters={}))
        self.assertEqual(self.stored(src), before)

    def test_role_defaults_stay_version_1_and_a_dashboard_started_from_one_is_version_2(self):
        rejected = self.api("put", f"/layout/default/{self.role_id}", json=self.v2(self.w("a")))
        self.assertEqual(rejected.status_code, 422)
        ok = self.api("put", f"/layout/default/{self.role_id}", json=self.layout("overview", "alerts", theme="dark"))
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["layout"]["version"], 1)
        self.assertNotIn("instance_id", ok.json()["layout"]["widgets"][0])
        stored_role = self.db_rows("SELECT layout_json, schema_version FROM dashboard_layouts WHERE role_id=%s", self.role_id)[0]
        self.assertEqual((stored_role["layout_json"]["version"], stored_role["schema_version"]), (1, 1))
        self.assertEqual(self.api("get", "/layout/default").json()["layout"]["version"], 1)

        start = self.create("From role", from_role_default=True)
        layout = self.api("get", f"/dashboards/{start}").json()["layout"]
        self.assertEqual((layout["version"], [x["instance_id"] for x in layout["widgets"]]), (2, ["overview", "alerts"]))
        self.save(start, self.v2(self.w("x"), self.w("y", x=6)))
        reset = self.api("post", f"/dashboards/{start}/reset").json()["layout"]
        self.assertEqual([x["instance_id"] for x in reset["widgets"]], ["overview", "alerts"])
        self.assertEqual(self.stored(start)["schema_version"], 2)

    # ---- ownership and storage -------------------------------------------------------------------------------------------
    def test_nobody_else_can_save_or_read_a_dashboard_with_repeated_widgets(self):
        mine = self.create("Mine")
        self.save(mine, self.v2(self.w("a"), self.w("b", x=6)))
        self.as_user(1)
        self.assertEqual(self.api("get", f"/dashboards/{mine}").status_code, 404)
        self.assertEqual(self.api("put", f"/dashboards/{mine}/layout", json=self.v2(self.w("z"))).status_code, 404)
        self.assertEqual(len(self.stored(mine)["layout_json"]["widgets"]), 2)

    def test_the_database_accepts_schema_versions_1_and_2_only_and_migration_029_is_repeatable(self):
        d = self.create("Versions")
        for version, ok in ((1, True), (2, True), (3, False), (0, False)):
            with self.subTest(version=version):
                try:
                    with self.conn.cursor() as cur:
                        cur.execute("UPDATE dashboards SET schema_version=%s WHERE dashboard_id=%s", (version, d))
                    self.conn.commit()
                    self.assertTrue(ok)
                except psycopg2.errors.CheckViolation:
                    self.conn.rollback()
                    self.assertFalse(ok)
        before = self.db_rows("SELECT dashboard_id, layout_json::text AS j, schema_version FROM dashboards ORDER BY dashboard_id")
        self.run_migration()
        self.run_migration()
        self.assertEqual(self.db_rows("SELECT dashboard_id, layout_json::text AS j, schema_version FROM dashboards ORDER BY dashboard_id"),
                         before)                                                     # no data was rewritten
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM schema_migrations WHERE version='029_dashboard_layout_v2'")[0]["n"], 1)

    # inherited Phase 1 tests are run by their own class
    for _name in [n for n in dir(base.MultipleDashboardsPostgresTests) if n.startswith("test_")]:
        locals()[_name] = None
    del _name


if __name__ == "__main__":
    unittest.main()
