"""PostgreSQL-backed dashboard-builder API checks (disposable DB only).

Opt in only from the isolated Compose API container with
ANZMA_DASHBOARD_TEST_DATABASE=1, PGHOST=db and PGDATABASE=anzma_dashboard_builder_test.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import json
import os
import threading
import unittest
import uuid

import psycopg2
import psycopg2.extras
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import dashboard_builder_api
from app.boxes.identity.impl.rbac import Authorization, Scope


ENABLED = (os.getenv("ANZMA_DASHBOARD_TEST_DATABASE") == "1"
           and os.getenv("PGHOST") == "db"
           and os.getenv("PGDATABASE") == "anzma_dashboard_builder_test")


@unittest.skipUnless(ENABLED, "requires the named isolated dashboard-builder PostgreSQL database")
class DashboardBuilderPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_config = {
            "host": os.environ["PGHOST"], "port": os.getenv("PGPORT", "5432"),
            "dbname": os.environ["PGDATABASE"], "user": os.getenv("PGUSER", "postgres"),
            "password": os.environ["PGPASSWORD"],
            "cursor_factory": psycopg2.extras.RealDictCursor,
        }
        cls.conn = psycopg2.connect(**cls.db_config)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            if cur.fetchone()["db"] != "anzma_dashboard_builder_test":
                raise RuntimeError("Refusing to run dashboard-builder tests outside the named disposable database")
            cur.execute("SELECT 1 FROM schema_migrations WHERE version='020_dashboard_layouts'")
            if cur.fetchone() is None:
                raise RuntimeError("Migration 020 must be applied on the disposable test database first")
            cur.execute("SELECT building_id FROM buildings WHERE building_code='MAIN-TOWER'")
            building = cur.fetchone()
            if building is None:
                cur.execute("SELECT building_id FROM buildings ORDER BY building_id LIMIT 1")
                building = cur.fetchone()
            cur.execute("SELECT code FROM system_types WHERE code='HVAC'")
            system = cur.fetchone()
            if building is None or system is None:
                raise RuntimeError("Seed building and HVAC system are required by the integration fixture")
            cls.building_id = building["building_id"]
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "conn"):
            cls.conn.close()

    def setUp(self):
        self.suffix = uuid.uuid4().hex[:12]
        self.role_id = None
        self.user_ids = []
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name, description) VALUES (%s, 'test-only') RETURNING role_id",
                        (f"dashboard-builder-test-{self.suffix}",))
            self.role_id = cur.fetchone()["role_id"]
            cur.execute("""INSERT INTO role_permissions(role_id, permission_code)
                            VALUES (%s,'dashboard.view'),(%s,'dashboard.customize'),
                                   (%s,'alerts.view'),(%s,'roles.manage')""",
                        (self.role_id, self.role_id, self.role_id, self.role_id))
            cur.execute("INSERT INTO role_scopes(role_id, building_id, system_type_code) VALUES (%s,%s,'HVAC')",
                        (self.role_id, self.building_id))
            for n in (1, 2):
                cur.execute("""INSERT INTO users(email, display_name, password_hash, status)
                                VALUES (%s,%s,'test-only','active') RETURNING user_id""",
                            (f"dashboard-{n}-{self.suffix}@example.test", f"Dashboard {n}"))
                user_id = cur.fetchone()["user_id"]
                self.user_ids.append(user_id)
                cur.execute("INSERT INTO user_roles(user_id, role_id) VALUES (%s,%s)", (user_id, self.role_id))
        self.conn.commit()
        self.current_user = self.user_ids[0]
        self.authz = Authorization(self.current_user, "dashboard@example.test",
                                   frozenset({"dashboard.view", "dashboard.customize", "alerts.view", "roles.manage"}),
                                   (Scope(self.building_id, "HVAC"),))
        app = FastAPI()
        app.include_router(dashboard_builder_api.create_router(SimpleNamespace(connection=self.connect)))
        app.dependency_overrides[dashboard_builder_api._authz] = lambda: self.authz
        self.client = TestClient(app)

    def tearDown(self):
        with self.conn.cursor() as cur:
            for user_id in self.user_ids:
                cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
            if self.role_id is not None:
                cur.execute("DELETE FROM roles WHERE role_id=%s", (self.role_id,))
        self.conn.commit()

    def connect(self):
        return psycopg2.connect(**self.db_config)

    @staticmethod
    def widget(widget_id, x=0):
        return {"widget_id": widget_id, "x": x, "y": 0, "w": 6, "h": 4, "config": {}}

    def test_user_role_default_restore_permissions_and_isolation(self):
        default_payload = {"version": 1, "theme": "light", "widgets": [self.widget("overview")]}
        saved_default = self.client.put(f"/api/v1/dashboard/layout/default/{self.role_id}", json=default_payload)
        self.assertEqual(saved_default.status_code, 200, saved_default.text)

        user_layout = {"version": 1, "theme": "dark", "widgets": [self.widget("alerts")]}
        saved = self.client.put("/api/v1/dashboard/layout", json=user_layout)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["layout"]["theme"], "dark")

        self.current_user = self.user_ids[1]
        self.authz = Authorization(self.current_user, "dashboard2@example.test",
                                   frozenset({"dashboard.view", "dashboard.customize", "alerts.view", "roles.manage"}),
                                   (Scope(self.building_id, "HVAC"),))
        role_default = self.client.get("/api/v1/dashboard/layout/default")
        self.assertEqual(role_default.status_code, 200, role_default.text)
        self.assertEqual(role_default.json()["layout"]["widgets"][0]["widget_id"], "overview")
        user2_default = self.client.get("/api/v1/dashboard/layout")
        self.assertEqual(user2_default.json()["source"], "role_default")
        self.assertEqual(self.client.get("/api/v1/dashboard/layout").json()["layout"]["widgets"][0]["widget_id"],
                         "overview")

        self.client.put("/api/v1/dashboard/layout", json={"version": 1, "theme": "system",
                                                           "widgets": [self.widget("trends")]})
        self.assertEqual(self.client.get("/api/v1/dashboard/layout").json()["layout"]["widgets"][0]["widget_id"],
                         "trends")
        self.current_user = self.user_ids[0]
        self.authz = Authorization(self.current_user, "dashboard@example.test",
                                   frozenset({"dashboard.view", "dashboard.customize", "alerts.view", "roles.manage"}),
                                   (Scope(self.building_id, "HVAC"),))
        user1_layout = self.client.get("/api/v1/dashboard/layout")
        self.assertEqual(user1_layout.json()["source"], "user")
        self.assertEqual(user1_layout.json()["layout"]["widgets"][0]["widget_id"], "alerts")
        restored = self.client.post("/api/v1/dashboard/layout/restore-default")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["layout"]["widgets"][0]["widget_id"], "overview")
        self.assertEqual(self.client.get("/api/v1/dashboard/layout").json()["source"], "role_default")

        # Re-save a now-authorized widget so the subsequent live permission
        # revocation proves the server filters an already persisted layout.
        self.assertEqual(self.client.put("/api/v1/dashboard/layout", json=user_layout).status_code, 200)

        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM role_permissions WHERE role_id=%s AND permission_code='alerts.view'",
                        (self.role_id,))
        self.conn.commit()
        # Mimic the middleware's freshly loaded authorization after a permission change.
        self.authz = Authorization(self.current_user, "dashboard@example.test",
                                   frozenset({"dashboard.view", "dashboard.customize", "roles.manage"}),
                                   (Scope(self.building_id, "HVAC"),))
        self.assertNotIn("alerts", {x["widget_id"] for x in self.client.get("/api/v1/dashboard/widgets").json()["widgets"]})
        current_layout = self.client.get("/api/v1/dashboard/layout").json()["layout"]
        self.assertNotIn("alerts", {x["widget_id"] for x in current_layout["widgets"]})

    def test_rejects_forbidden_invalid_and_out_of_scope_layouts(self):
        payload = {"version": 1, "theme": "system", "widgets": [self.widget("data_gaps")]}
        self.assertEqual(self.client.put("/api/v1/dashboard/layout", json=payload).status_code, 403)
        payload = {"version": 1, "theme": "neon", "widgets": []}
        self.assertEqual(self.client.put("/api/v1/dashboard/layout", json=payload).status_code, 422)
        with self.conn.cursor() as cur:
            cur.execute("SELECT building_code FROM buildings WHERE building_id<>%s ORDER BY building_id LIMIT 1",
                        (self.building_id,))
            other = cur.fetchone()
        if other:
            payload = {"version": 1, "theme": "system", "widgets": [
                {**self.widget("overview"), "config": {"building_code": other["building_code"]}}
            ]}
            self.assertEqual(self.client.put("/api/v1/dashboard/layout", json=payload).status_code, 403)


@unittest.skipUnless(ENABLED, "requires the named isolated dashboard-builder PostgreSQL database")
class MultipleDashboardsPostgresTests(unittest.TestCase):
    """Multiple dashboards per user (migration 028): independence, ownership, defaults, legacy compatibility, RBAC and scope."""
    PERMS = frozenset({"dashboard.view", "dashboard.customize", "alerts.view", "roles.manage"})
    MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "028_dashboards.sql"

    @classmethod
    def setUpClass(cls):
        cls.db_config = {
            "host": os.environ["PGHOST"], "port": os.getenv("PGPORT", "5432"),
            "dbname": os.environ["PGDATABASE"], "user": os.getenv("PGUSER", "postgres"),
            "password": os.environ["PGPASSWORD"],
            "cursor_factory": psycopg2.extras.RealDictCursor,
        }
        cls.conn = psycopg2.connect(**cls.db_config)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            if cur.fetchone()["db"] != "anzma_dashboard_builder_test":
                raise RuntimeError("Refusing to run dashboard tests outside the named disposable database")
            cur.execute("SELECT 1 FROM schema_migrations WHERE version='028_dashboards'")
            if cur.fetchone() is None:
                raise RuntimeError("Migration 028 must be applied on the disposable test database first")
            cur.execute("SELECT building_id FROM buildings WHERE building_code='MAIN-TOWER'")
            building = cur.fetchone() or {}
            if not building:
                cur.execute("SELECT building_id FROM buildings ORDER BY building_id LIMIT 1")
                building = cur.fetchone()
            cls.building_id = building["building_id"]
            cur.execute("SELECT building_code FROM buildings WHERE building_id=%s", (cls.building_id,))
            cls.building_code = cur.fetchone()["building_code"]
            cur.execute("SELECT building_code FROM buildings WHERE building_id<>%s ORDER BY building_id LIMIT 1",
                        (cls.building_id,))
            other = cur.fetchone()
            cls.other_building = other["building_code"] if other else None
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "conn"):
            cls.conn.close()

    def setUp(self):
        self.suffix = uuid.uuid4().hex[:12]
        self.user_ids = []
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name, description) VALUES (%s, 'test-only') RETURNING role_id",
                        (f"multi-dashboard-test-{self.suffix}",))
            self.role_id = cur.fetchone()["role_id"]
            cur.execute("""INSERT INTO role_permissions(role_id, permission_code)
                            VALUES (%s,'dashboard.view'),(%s,'dashboard.customize'),(%s,'alerts.view'),(%s,'roles.manage')""",
                        (self.role_id,) * 4)
            cur.execute("INSERT INTO role_scopes(role_id, building_id, system_type_code) VALUES (%s,%s,'HVAC')",
                        (self.role_id, self.building_id))
            for n in (1, 2, 3):
                cur.execute("""INSERT INTO users(email, display_name, password_hash, status)
                                VALUES (%s,%s,'test-only','active') RETURNING user_id""",
                            (f"multi-{n}-{self.suffix}@example.test", f"Multi {n}"))
                user_id = cur.fetchone()["user_id"]
                self.user_ids.append(user_id)
                cur.execute("INSERT INTO user_roles(user_id, role_id) VALUES (%s,%s)", (user_id, self.role_id))
        self.conn.commit()
        self.app = FastAPI()
        self.app.include_router(dashboard_builder_api.create_router(SimpleNamespace(connection=self.connect)))
        self.app.dependency_overrides[dashboard_builder_api._authz] = lambda: self.authz
        self.client = TestClient(self.app)
        self.as_user(0)

    def tearDown(self):
        with self.conn.cursor() as cur:
            for user_id in self.user_ids:
                cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))   # cascades to dashboards and legacy layouts
            cur.execute("DELETE FROM roles WHERE role_id=%s", (self.role_id,))
        self.conn.commit()

    def connect(self):
        return psycopg2.connect(**self.db_config)

    def as_user(self, index, permissions=None):
        user_id = self.user_ids[index]
        self.authz = Authorization(user_id, f"multi-{index}@example.test", frozenset(permissions or self.PERMS),
                                   (Scope(self.building_id, "HVAC"),))

    @staticmethod
    def layout(*widget_ids, theme="system", config=None):
        return {"version": 1, "theme": theme, "widgets": [
            {"widget_id": w, "x": 0, "y": i * 4, "w": 6, "h": 4, "config": dict(config or {})}
            for i, w in enumerate(widget_ids)]}

    def api(self, method, path, **kwargs):
        return getattr(self.client, method)(f"/api/v1/dashboard{path}", **kwargs)

    def create(self, name, **extra):
        response = self.api("post", "/dashboards", json={"name": name, **extra})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["dashboard"]["dashboard_id"]

    def save(self, dashboard_id, layout):
        response = self.api("put", f"/dashboards/{dashboard_id}/layout", json=layout)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def widget_ids(self, dashboard_id):
        response = self.api("get", f"/dashboards/{dashboard_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return [w["widget_id"] for w in response.json()["layout"]["widgets"]]

    def listing(self):
        body = self.api("get", "/dashboards").json()
        return body, {d["name"]: d for d in body["dashboards"]}

    def run_migration(self):
        conn = psycopg2.connect(**self.db_config)
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute(self.MIGRATION.read_text(encoding="utf-8"))
        finally:
            conn.close()

    def db_rows(self, sql, *params):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        self.conn.commit()
        return rows

    # ---- migration -------------------------------------------------------------------------------------------------------
    def test_migration_copies_each_user_layout_once_and_leaves_legacy_and_role_rows_alone(self):
        legacy = self.layout("overview", "trends", theme="dark", config={"hours": 12})
        legacy["widgets"][1]["config"] = {"hours": 6, "system_type": "HVAC", "unknown_future_key": "kept"}
        role_layout = self.layout("alerts")
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO dashboard_layouts(user_id, layout_json, created_by) VALUES (%s,%s::jsonb,%s) "
                        "RETURNING dashboard_layout_id", (self.user_ids[0], json.dumps(legacy), self.user_ids[0]))
            legacy_id = cur.fetchone()["dashboard_layout_id"]
            cur.execute("INSERT INTO dashboard_layouts(role_id, layout_json) VALUES (%s,%s::jsonb)",
                        (self.role_id, json.dumps(role_layout)))
        self.conn.commit()
        before_legacy = self.db_rows("SELECT dashboard_layout_id, user_id, role_id, layout_json::text AS j FROM dashboard_layouts "
                                     "WHERE user_id=%s OR role_id=%s ORDER BY dashboard_layout_id", self.user_ids[0], self.role_id)

        self.run_migration()
        rows = self.db_rows("""SELECT d.name, d.is_default, d.migrated_from_layout_id, d.schema_version,
                                      d.layout_json::text = l.layout_json::text AS identical
                                 FROM dashboards d JOIN dashboard_layouts l ON l.dashboard_layout_id=d.migrated_from_layout_id
                                WHERE d.owner_user_id=%s""", self.user_ids[0])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["name"], rows[0]["is_default"], rows[0]["migrated_from_layout_id"], rows[0]["identical"]),
                         ("My dashboard", True, legacy_id, True))
        # a user who never saved a layout gets nothing; role defaults are not turned into dashboards
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboards WHERE owner_user_id=%s", self.user_ids[1])[0]["n"], 0)
        self.assertEqual(self.db_rows("""SELECT count(*) AS n FROM dashboards d JOIN dashboard_layouts l
                                          ON l.dashboard_layout_id=d.migrated_from_layout_id WHERE l.role_id=%s""",
                                      self.role_id)[0]["n"], 0)
        # the legacy table is untouched
        self.assertEqual(self.db_rows("SELECT dashboard_layout_id, user_id, role_id, layout_json::text AS j FROM dashboard_layouts "
                                      "WHERE user_id=%s OR role_id=%s ORDER BY dashboard_layout_id", self.user_ids[0], self.role_id),
                         before_legacy)

        # running it again, even after the user renamed it and added another dashboard, copies nothing twice
        self.as_user(0)
        migrated = self.listing()[1]["My dashboard"]["dashboard_id"]
        self.assertEqual(self.api("patch", f"/dashboards/{migrated}", json={"name": "Renamed"}).status_code, 200)
        self.create("Another")
        self.run_migration()
        self.run_migration()
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboards WHERE owner_user_id=%s", self.user_ids[0])[0]["n"], 2)
        self.assertEqual(set(self.listing()[1]), {"Renamed", "Another"})

    def test_database_enforces_one_default_unique_name_and_name_shape(self):
        first = self.create("Ops")
        with self.conn.cursor() as cur:
            for sql, params in (
                ("INSERT INTO dashboards(owner_user_id,name,is_default,layout_json) VALUES (%s,'ops',false,'{}'::jsonb)", (self.user_ids[0],)),
                ("INSERT INTO dashboards(owner_user_id,name,is_default,layout_json) VALUES (%s,'Second',true,'{}'::jsonb)", (self.user_ids[0],)),
                ("INSERT INTO dashboards(owner_user_id,name,is_default,layout_json) VALUES (%s,' padded ',false,'{}'::jsonb)", (self.user_ids[0],)),
                ("INSERT INTO dashboards(owner_user_id,name,is_default,layout_json) VALUES (%s,'Arr',false,'[]'::jsonb)", (self.user_ids[0],)),
            ):
                cur.execute("SAVEPOINT s")
                with self.assertRaises(psycopg2.errors.Error, msg=sql):
                    cur.execute(sql, params)
                cur.execute("ROLLBACK TO SAVEPOINT s")
        self.conn.rollback()
        self.assertEqual(self.widget_ids(first), [])

    # ---- the Phase 1 milestone: independent dashboards that keep their own configuration ------------------------------------
    def test_two_dashboards_keep_their_own_layouts_across_switching_new_clients_and_default_changes(self):
        ops = self.create("Operations")
        hvac = self.create("HVAC", description="Plant room")
        listing, by_name = self.listing()
        self.assertEqual([listing["default_dashboard_id"], by_name["Operations"]["is_default"], by_name["HVAC"]["is_default"]],
                         [ops, True, False])          # the first dashboard becomes the default
        self.save(ops, self.layout("overview", "alerts", theme="dark"))
        self.save(hvac, self.layout("trends", config={"hours": 6, "system_type": "HVAC", "building_code": self.building_code}))
        self.assertEqual(self.widget_ids(ops), ["overview", "alerts"])
        self.assertEqual(self.widget_ids(hvac), ["trends"])

        # editing one never changes the other
        self.save(ops, self.layout("alerts"))
        self.assertEqual(self.widget_ids(hvac), ["trends"])
        hvac_body = self.api("get", f"/dashboards/{hvac}").json()
        self.assertEqual(hvac_body["layout"]["widgets"][0]["config"],
                         {"hours": 6, "system_type": "HVAC", "building_code": self.building_code})
        self.assertEqual(hvac_body["dashboard"]["description"], "Plant room")

        # "refresh / log out and in": a brand-new app and client read exactly the same stored state
        fresh = TestClient(self.app)
        self.assertEqual(fresh.get(f"/api/v1/dashboard/dashboards/{ops}").json()["layout"]["widgets"][0]["widget_id"], "alerts")
        self.assertEqual(fresh.get(f"/api/v1/dashboard/dashboards/{hvac}").json()["layout"], hvac_body["layout"])

        # changing the default moves the single flag and changes nothing else
        moved = self.api("post", f"/dashboards/{hvac}/default")
        self.assertEqual((moved.status_code, moved.json()["dashboard"]["is_default"]), (200, True))
        listing, by_name = self.listing()
        self.assertEqual((listing["default_dashboard_id"], by_name["Operations"]["is_default"]), (hvac, False))
        self.assertEqual(self.widget_ids(ops), ["alerts"])

    def test_rename_description_duplicate_names_cap_and_deletion_rules(self):
        a, b = self.create("Alpha"), self.create("Beta")
        self.assertEqual(self.api("post", "/dashboards", json={"name": "alpha"}).status_code, 409)       # case-insensitive
        self.assertEqual(self.api("post", "/dashboards", json={"name": "   "}).status_code, 422)
        self.assertEqual(self.api("post", "/dashboards", json={"name": "x", "copy_from": a, "from_role_default": True}).status_code, 422)
        renamed = self.api("patch", f"/dashboards/{b}", json={"name": "  Gamma  ", "description": "  about  "})
        self.assertEqual((renamed.status_code, renamed.json()["dashboard"]["name"], renamed.json()["dashboard"]["description"]),
                         (200, "Gamma", "about"))
        self.assertIsNone(self.api("patch", f"/dashboards/{b}", json={"description": None}).json()["dashboard"]["description"])
        self.assertEqual(self.api("patch", f"/dashboards/{b}", json={"name": "ALPHA"}).status_code, 409)
        self.assertEqual(self.api("patch", f"/dashboards/{b}", json={}).status_code, 422)
        self.assertEqual(self.api("patch", f"/dashboards/{b}", json={"name": None}).status_code, 422)
        self.assertEqual(self.api("patch", f"/dashboards/{b}", json={"name": "Gamma"}).status_code, 200)  # own name again is fine

        # deleting the default promotes the most recently changed other dashboard; deleting the last leaves none
        deleted = self.api("delete", f"/dashboards/{a}")
        self.assertEqual(deleted.json(), {"deleted_dashboard_id": a, "default_dashboard_id": b})
        self.assertEqual(self.api("get", f"/dashboards/{a}").status_code, 404)
        last = self.api("delete", f"/dashboards/{b}")
        self.assertEqual(last.json(), {"deleted_dashboard_id": b, "default_dashboard_id": None})
        self.assertEqual(self.listing()[0], {"dashboards": [], "default_dashboard_id": None,
                                             "max_dashboards": dashboard_builder_api.MAX_DASHBOARDS})
        self.assertEqual(self.api("get", "/layout").json()["source"], "role_default")

    def test_a_user_can_have_at_most_the_configured_number_of_dashboards(self):
        for n in range(dashboard_builder_api.MAX_DASHBOARDS):
            self.create(f"D{n}")
        over = self.api("post", "/dashboards", json={"name": "One too many"})
        self.assertEqual(over.status_code, 409, over.text)
        self.as_user(1)                       # the cap is per owner
        self.create("Mine")

    def test_copy_is_independent_and_role_default_start_uses_the_role_default(self):
        source = self.create("Source")
        self.save(source, self.layout("overview", "alerts", theme="light"))
        copy = self.create("Copy", copy_from=source)
        self.assertEqual(self.widget_ids(copy), ["overview", "alerts"])
        self.assertEqual(self.api("get", f"/dashboards/{copy}").json()["layout"]["theme"], "light")
        self.save(copy, self.layout("trends"))
        self.assertEqual(self.widget_ids(source), ["overview", "alerts"])           # the original is untouched
        self.assertEqual(self.listing()[0]["default_dashboard_id"], source)          # a copy never steals the default

        saved = self.api("put", f"/layout/default/{self.role_id}", json=self.layout("overview", theme="dark"))
        self.assertEqual(saved.status_code, 200, saved.text)
        from_default = self.create("From role default", from_role_default=True)
        self.assertEqual(self.widget_ids(from_default), ["overview"])
        self.save(from_default, self.layout("alerts"))
        reset = self.api("post", f"/dashboards/{from_default}/reset")
        self.assertEqual([w["widget_id"] for w in reset.json()["layout"]["widgets"]], ["overview"])
        self.assertEqual(self.widget_ids(copy), ["trends"])                           # reset touched one dashboard only
        self.assertEqual(self.api("post", "/dashboards", json={"name": "Nope", "copy_from": 99999999}).status_code, 404)

    # ---- ownership, RBAC and data scope ------------------------------------------------------------------------------------
    def test_nobody_can_read_change_copy_or_delete_someone_elses_dashboard(self):
        mine = self.create("Private")
        self.save(mine, self.layout("overview"))
        self.as_user(1)
        self.assertEqual(self.listing()[0]["dashboards"], [])
        for method, path, kwargs in (
                ("get", f"/dashboards/{mine}", {}), ("patch", f"/dashboards/{mine}", {"json": {"name": "Taken"}}),
                ("put", f"/dashboards/{mine}/layout", {"json": self.layout("overview")}),
                ("post", f"/dashboards/{mine}/default", {}), ("post", f"/dashboards/{mine}/reset", {}),
                ("delete", f"/dashboards/{mine}", {}), ("post", "/dashboards", {"json": {"name": "Steal", "copy_from": mine}})):
            response = self.api(method, path, **kwargs)
            self.assertEqual(response.status_code, 404, (method, path, response.text))   # existence is not revealed either
        self.as_user(0)
        self.assertEqual(self.widget_ids(mine), ["overview"])
        self.assertEqual(self.listing()[1]["Private"]["dashboard_id"], mine)

    def test_changes_need_dashboard_customize_but_reading_does_not(self):
        mine = self.create("Readable")
        self.as_user(0, permissions={"dashboard.view", "alerts.view"})
        self.assertEqual(self.api("get", "/dashboards").status_code, 200)
        self.assertEqual(self.api("get", f"/dashboards/{mine}").status_code, 200)
        for method, path, kwargs in (("post", "/dashboards", {"json": {"name": "No"}}),
                                     ("patch", f"/dashboards/{mine}", {"json": {"name": "No"}}),
                                     ("put", f"/dashboards/{mine}/layout", {"json": self.layout()}),
                                     ("post", f"/dashboards/{mine}/default", {}), ("post", f"/dashboards/{mine}/reset", {}),
                                     ("delete", f"/dashboards/{mine}", {})):
            self.assertEqual(self.api(method, path, **kwargs).status_code, 403, (method, path))

    def test_a_dashboard_never_shows_or_copies_more_than_its_owner_may_use_today(self):
        mine = self.create("Scoped")
        self.save(mine, self.layout("overview", "alerts"))
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM role_permissions WHERE role_id=%s AND permission_code='alerts.view'", (self.role_id,))
        self.conn.commit()
        self.as_user(0, permissions={"dashboard.view", "dashboard.customize", "roles.manage"})   # what the middleware would now load
        self.assertEqual(self.widget_ids(mine), ["overview"])                         # stored, but not shown any more
        copy = self.create("Scoped copy", copy_from=mine)
        self.assertEqual(self.widget_ids(copy), ["overview"])                          # and not carried into a copy
        refused = self.api("put", f"/dashboards/{mine}/layout", json=self.layout("alerts"))
        self.assertEqual(refused.status_code, 403, refused.text)

    def test_a_layout_cannot_name_a_building_outside_the_users_scope(self):
        if self.other_building is None:
            self.skipTest("needs a second building in the seed data")
        mine = self.create("Scope")
        outside = self.layout("overview", config={"building_code": self.other_building})
        self.assertEqual(self.api("put", f"/dashboards/{mine}/layout", json=outside).status_code, 403)
        self.assertEqual(self.widget_ids(mine), [])
        self.assertEqual(self.api("put", f"/dashboards/{mine}/layout", json=self.layout("overview", theme="neon")).status_code, 422)

    # ---- the old single-layout routes keep working on top of the new storage -------------------------------------------------
    def test_legacy_layout_routes_follow_the_default_dashboard(self):
        self.assertEqual(self.api("get", "/layout").json()["source"], "role_default")
        saved = self.api("put", "/layout", json=self.layout("overview", theme="dark"))
        self.assertEqual((saved.status_code, saved.json()["source"]), (200, "user"))
        listing, by_name = self.listing()
        self.assertEqual(list(by_name), ["My dashboard"])                             # created on first customization
        first = by_name["My dashboard"]["dashboard_id"]
        second = self.create("Second")
        self.save(second, self.layout("alerts"))

        self.api("put", "/layout", json=self.layout("trends"))                         # writes the default only
        self.assertEqual(self.widget_ids(first), ["trends"])
        self.assertEqual(self.widget_ids(second), ["alerts"])
        self.api("post", f"/dashboards/{second}/default")
        self.assertEqual([w["widget_id"] for w in self.api("get", "/layout").json()["layout"]["widgets"]], ["alerts"])

        # several dashboards: restore-default resets the default one's content and destroys no dashboard
        self.api("put", f"/layout/default/{self.role_id}", json=self.layout("overview"))
        restored = self.api("post", "/layout/restore-default")
        self.assertEqual((restored.status_code, restored.json()["source"]), (200, "role_default"))
        self.assertEqual(self.widget_ids(second), ["overview"])
        self.assertEqual(self.widget_ids(first), ["trends"])
        self.assertEqual(len(self.listing()[0]["dashboards"]), 2)
        # one dashboard: restore-default removes it, exactly as the old route removed the saved layout
        self.api("delete", f"/dashboards/{second}")
        self.assertEqual(self.api("post", "/layout/restore-default").json()["source"], "role_default")
        self.assertEqual(self.listing()[0]["dashboards"], [])

    def test_parallel_first_creations_leave_exactly_one_default_and_no_duplicate_names(self):
        outcomes = []

        def make(n, name):
            response = TestClient(self.app).post("/api/v1/dashboard/dashboards", json={"name": name})
            outcomes.append((n, response.status_code))

        threads = [threading.Thread(target=make, args=(n, f"P{n % 4}")) for n in range(8)]   # 8 requests, 4 distinct names
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(code for _, code in outcomes)
        self.assertEqual(codes, [201] * 4 + [409] * 4, outcomes)
        rows = self.db_rows("SELECT is_default FROM dashboards WHERE owner_user_id=%s", self.user_ids[0])
        self.assertEqual((len(rows), sum(1 for r in rows if r["is_default"])), (4, 1))


if __name__ == "__main__":
    unittest.main()
