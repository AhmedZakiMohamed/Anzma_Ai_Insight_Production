"""PostgreSQL-backed dashboard-builder API checks (disposable DB only).

Opt in only from the isolated Compose API container with
ANZMA_DASHBOARD_TEST_DATABASE=1, PGHOST=db and PGDATABASE=anzma_dashboard_builder_test.
"""
from __future__ import annotations

from types import SimpleNamespace
import os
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


if __name__ == "__main__":
    unittest.main()
