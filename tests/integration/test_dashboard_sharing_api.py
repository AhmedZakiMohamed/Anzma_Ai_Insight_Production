"""PostgreSQL-backed checks for Phase 3 (dashboard sharing, per-user defaults, edit access and conflicts, migration 030).

Same opt-in as test_dashboard_builder_api.py: the isolated API container with ANZMA_DASHBOARD_TEST_DATABASE=1, PGHOST=db and
PGDATABASE=anzma_dashboard_builder_test. Reuses that module's fixture. Users: 0 = owner, 1 and 2 = recipients (all in the fixture
role, building MAIN, system HVAC); user 3 is created here and is in no role at all."""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.boxes.identity.impl import admin
from app.boxes.identity.impl.rbac import Authorization, Scope
from tests.integration import test_dashboard_builder_api as base


@unittest.skipUnless(base.ENABLED, "requires the named isolated dashboard-builder PostgreSQL database")
class DashboardSharingPostgresTests(base.MultipleDashboardsPostgresTests):
    MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "030_dashboard_sharing.sql"
    OWNER = frozenset({"dashboard.view", "dashboard.customize", "dashboard.share", "alerts.view"})

    def setUp(self):
        super().setUp()
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO users(email, display_name, password_hash, status)
                            VALUES (%s,'Loner','test-only','active') RETURNING user_id""", (f"loner-{self.suffix}@example.test",))
            self.user_ids.append(cur.fetchone()["user_id"])                      # index 3: in no role
            cur.execute("INSERT INTO roles(name, description) VALUES (%s,'test-only') RETURNING role_id",
                        (f"sharing-role-b-{self.suffix}",))
            self.role_b = cur.fetchone()["role_id"]
            cur.execute("INSERT INTO user_roles(user_id, role_id) VALUES (%s,%s)", (self.user_ids[2], self.role_b))
        self.conn.commit()

    def tearDown(self):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (self.user_ids,))   # grants and dashboards cascade
            cur.execute("DELETE FROM roles WHERE role_id=%s", (self.role_b,))
        self.conn.commit()
        super().tearDown()

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def acting(self, index, permissions=None, scopes=None):
        self.authz = Authorization(self.user_ids[index], f"user{index}-{self.suffix}@example.test",
                                   frozenset(permissions if permissions is not None else self.OWNER),
                                   tuple(scopes) if scopes is not None else (Scope(self.building_id, "HVAC"),))

    def recipient(self, index=1, permissions=None, scopes=None):
        self.acting(index, permissions if permissions is not None else {"dashboard.view", "dashboard.customize", "alerts.view"}, scopes)

    def shared_dashboard(self, *recipients, access="view", name="Shared", widgets=("overview", "alerts")):
        """Owner (index 0) creates a dashboard with ``widgets`` and shares it with ('user'|'role', id) recipients."""
        self.acting(0)
        d = self.create(name)
        self.save(d, self.layout(*widgets))
        if recipients:
            self.share(d, *[(t, i, access) for t, i in recipients])
        return d

    def share(self, d, *grants, expect=200):
        self.acting(0, self.OWNER | {"roles.manage"})   # an owner who does not hold a role may only offer it with roles.manage
        r = self.api("put", f"/dashboards/{d}/grants",
                     json={"grants": [{"grantee_type": t, "grantee_id": i, "access": a} for t, i, a in grants]})
        self.assertEqual(r.status_code, expect, r.text)
        return r

    def version(self, d):
        return self.db_rows("SELECT version FROM dashboards WHERE dashboard_id=%s", d)[0]["version"]

    def put_layout(self, d, layout, version=None, expect=200):
        headers = {"If-Match": str(version)} if version is not None else {}
        r = self.api("put", f"/dashboards/{d}/layout", json=layout, headers=headers)
        self.assertEqual(r.status_code, expect, r.text)
        return r

    def audit_rows(self, action):
        return self.db_rows("SELECT * FROM audit_log WHERE action=%s AND actor_user_id = ANY(%s) ORDER BY audit_id",
                            action, self.user_ids)

    def ids_of(self, listing_body):
        return {x["dashboard_id"]: x for x in listing_body["dashboards"]}

    # ---- view sharing (3A) -----------------------------------------------------------------------------------------------
    def test_a_user_grant_gives_view_access_only_to_that_user(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1)
        body = self.api("get", "/dashboards").json()
        item = self.ids_of(body)[d]
        self.assertEqual((item["access"], item["owner_name"], item["shared_with_count"], item["is_default"]),
                         ("view", "Multi 1", None, False))
        self.assertFalse(self.api("get", f"/dashboards/{d}").json()["dashboard"]["is_default"])   # never the owner's default
        opened = self.api("get", f"/dashboards/{d}")
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual([w["widget_id"] for w in opened.json()["layout"]["widgets"]], ["overview", "alerts"])
        self.assertEqual(opened.json()["dashboard"]["access"], "view")
        self.recipient(2)                                       # someone not shared with: 404, indistinguishable from missing
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)
        self.assertNotIn(d, self.ids_of(self.api("get", "/dashboards").json()))
        self.assertEqual(self.api("get", "/dashboards/987654321").status_code, 404)

    def test_a_view_recipient_cannot_change_rename_reset_delete_or_share(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        before = self.db_rows("SELECT layout_json::text AS j, name, version FROM dashboards WHERE dashboard_id=%s", d)
        self.recipient(1, {"dashboard.view", "dashboard.customize", "dashboard.share", "alerts.view"})
        self.put_layout(d, self.layout("trends"), version=1, expect=403)
        self.assertEqual(self.api("patch", f"/dashboards/{d}", json={"name": "Mine now"}).status_code, 403)
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 403)
        self.assertEqual(self.api("delete", f"/dashboards/{d}").status_code, 403)
        self.assertEqual(self.api("get", f"/dashboards/{d}/grants").status_code, 403)
        self.assertEqual(self.api("put", f"/dashboards/{d}/grants", json={"grants": []}).status_code, 403)
        self.assertEqual(self.db_rows("SELECT layout_json::text AS j, name, version FROM dashboards WHERE dashboard_id=%s", d), before)

    def test_a_role_grant_follows_role_membership_in_both_directions(self):
        d = self.shared_dashboard(("role", self.role_b))
        self.recipient(2)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 200)
        self.recipient(1)                                       # not in role B
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)
        with self.conn.cursor() as cur:                         # joins the role: access at once
            cur.execute("INSERT INTO user_roles(user_id, role_id) VALUES (%s,%s)", (self.user_ids[1], self.role_b))
        self.conn.commit()
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 200)
        with self.conn.cursor() as cur:                         # leaves the role: access gone at once
            cur.execute("DELETE FROM user_roles WHERE user_id=%s AND role_id=%s", (self.user_ids[1], self.role_b))
        self.conn.commit()
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)

    def test_the_best_of_a_user_grant_and_a_role_grant_wins_and_edit_needs_customize(self):
        d = self.shared_dashboard(("role", self.role_b), ("user", self.user_ids[2]))
        self.share(d, ("role", self.role_b, "view"), ("user", self.user_ids[2], "edit"))
        self.recipient(2)
        self.assertEqual(self.ids_of(self.api("get", "/dashboards").json())[d]["access"], "edit")
        self.recipient(2, {"dashboard.view", "alerts.view"})    # an edit grant never outranks the caller's own permissions
        self.assertEqual(self.ids_of(self.api("get", "/dashboards").json())[d]["access"], "view")
        self.put_layout(d, self.layout("overview"), version=1, expect=403)

    def test_revoking_access_takes_effect_on_the_next_request_and_the_dashboard_survives(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 200)
        self.share(d)                                           # owner removes everyone
        self.recipient(1)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)
        self.acting(0)
        self.assertEqual(self.widget_ids(d), ["overview", "alerts"])
        self.assertEqual([r["detail"]["recipients"][0]["name"] for r in self.audit_rows("dashboard.unshared")], ["Multi 2"])

    def test_sharing_never_grants_data_the_viewer_is_not_allowed(self):
        self.acting(0)
        d = self.create("Rich")
        mine = self.layout("overview", "alerts", "trends")
        mine["widgets"][1]["config"] = {"building_code": self.building_code, "system_type": "HVAC"}
        self.save(d, {**mine, "version": 1})
        self.share(d, ("user", self.user_ids[1], "view"), ("user", self.user_ids[2], "view"))
        # 1: lost alerts.view and trends needs dashboard.view only -> sees overview and trends, not alerts
        self.recipient(1, {"dashboard.view"})
        shown = self.api("get", f"/dashboards/{d}").json()
        self.assertEqual([w["widget_id"] for w in shown["layout"]["widgets"]], ["overview", "trends"])
        self.assertEqual(shown["hidden_widget_count"], 1)
        self.assertNotIn("alerts", json.dumps(shown))            # a neutral count only, never the hidden widget's details
        # 2: a different building scope -> the building-scoped alerts widget is hidden
        if self.other_building:
            with self.conn.cursor() as cur:
                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (self.other_building,))
                other_id = cur.fetchone()["building_id"]
            self.recipient(2, scopes=[Scope(other_id, "HVAC")])
            shown = self.api("get", f"/dashboards/{d}").json()
            self.assertNotIn("alerts", [w["widget_id"] for w in shown["layout"]["widgets"]])
            self.assertGreaterEqual(shown["hidden_widget_count"], 1)
        # the owner still has everything and storage is untouched
        self.acting(0)
        self.assertEqual(self.widget_ids(d), ["overview", "alerts", "trends"])
        self.assertEqual(self.api("get", f"/dashboards/{d}").json()["hidden_widget_count"], 0)

    def test_saved_filters_outside_the_viewers_scope_are_hidden_from_them(self):
        self.acting(0)
        d = self.create("Filtered")
        self.save(d, {"version": 2, "theme": "system", "widgets": [], "filters": {"hours": 12, "system_type": "HVAC"}})
        self.share(d, ("user", self.user_ids[1], "view"))
        self.recipient(1, scopes=[Scope(self.building_id, "CCTV")])
        self.assertEqual(self.api("get", f"/dashboards/{d}").json()["layout"]["filters"], {"hours": 12})

    def test_a_copy_of_a_shared_dashboard_is_the_recipients_own_and_independent(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1)
        copy = self.create("My copy", copy_from=d)
        detail = self.api("get", f"/dashboards/{copy}").json()
        self.assertEqual((detail["dashboard"]["access"], detail["dashboard"]["is_default"]), ("owner", True))
        self.assertEqual([w["widget_id"] for w in detail["layout"]["widgets"]], ["overview", "alerts"])
        self.save(copy, self.layout("trends"))
        self.acting(0)
        self.assertEqual(self.widget_ids(d), ["overview", "alerts"])           # the original is untouched
        self.assertEqual(self.api("get", f"/dashboards/{copy}").status_code, 404)

    def test_a_copy_cannot_carry_widgets_the_recipient_cannot_use(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1, {"dashboard.view", "dashboard.customize"})           # no alerts.view
        copy = self.create("Narrow copy", copy_from=d)
        self.assertEqual(self.widget_ids(copy), ["overview"])
        self.assertEqual(self.db_rows("SELECT layout_json->'widgets' AS w FROM dashboards WHERE dashboard_id=%s", copy)[0]["w"][0]["widget_id"],
                         "overview")

    def test_shared_dashboards_do_not_count_toward_the_recipients_limit(self):
        self.acting(0)
        ids = []
        for n in range(5):
            ids.append(self.create(f"Shared {n}"))
        self.share(ids[0], ("user", self.user_ids[1], "view"))
        for d in ids[1:]:
            self.share(d, ("user", self.user_ids[1], "view"))
        self.recipient(1)
        body = self.api("get", "/dashboards").json()
        self.assertEqual(len([x for x in body["dashboards"] if x["access"] == "view"]), 5)
        for n in range(20):                                                   # all 20 of the recipient's own still fit
            self.create(f"Own {n}")
        refused = self.api("post", "/dashboards", json={"name": "One too many"})
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self.api("get", "/dashboards").json()["max_dashboards"], 20)

    # ---- per-user default (D8) -------------------------------------------------------------------------------------------
    def test_each_user_has_an_independent_default_dashboard(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), ("user", self.user_ids[2]))
        self.acting(0)
        owner_default = self.api("get", "/dashboards").json()["default_dashboard_id"]
        self.assertEqual(owner_default, d)
        self.recipient(1)
        own = self.create("Mine")                                             # recipient 1's own default
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], own)
        made = self.api("post", f"/dashboards/{d}/default")
        self.assertEqual(made.status_code, 200, made.text)
        self.assertTrue(made.json()["dashboard"]["is_default"])
        body = self.api("get", "/dashboards").json()
        self.assertEqual(body["default_dashboard_id"], d)
        self.assertEqual(sorted(x["dashboard_id"] for x in body["dashboards"] if x["is_default"]), [d])   # exactly one
        self.assertEqual(self.db_rows("SELECT is_default FROM dashboards WHERE dashboard_id=%s", own)[0]["is_default"], True)  # owner flag kept
        self.recipient(2)
        self.assertIsNone(self.api("get", "/dashboards").json()["default_dashboard_id"])   # untouched for others
        self.acting(0)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], d)
        self.recipient(1)                                                     # choosing an own one again clears the preference
        self.assertEqual(self.api("post", f"/dashboards/{own}/default").status_code, 200)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], own)

    def test_a_default_that_is_revoked_or_deleted_falls_back_cleanly(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1)
        own = self.create("Mine")
        self.api("post", f"/dashboards/{d}/default")
        self.share(d)                                                         # revoked
        self.recipient(1)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], own)
        self.share(d, ("user", self.user_ids[1], "view"))                     # and shared again: the old choice returns
        self.recipient(1)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], d)
        self.acting(0)
        self.assertEqual(self.api("delete", f"/dashboards/{d}").status_code, 200)   # deleted: preference cascades away
        self.recipient(1)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], own)
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboard_user_prefs WHERE user_id=%s", self.user_ids[1])[0]["n"], 0)

    def test_a_view_only_user_can_pick_a_shared_default_but_still_cannot_own_dashboards(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.recipient(1, {"dashboard.view", "alerts.view"})
        self.assertEqual(self.api("post", f"/dashboards/{d}/default").status_code, 200)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], d)
        self.assertEqual(self.api("post", "/dashboards", json={"name": "Nope"}).status_code, 403)
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 403)

    def test_deleting_the_owners_default_promotes_within_their_own_dashboards_only(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        other = self.create("Other")
        self.assertEqual(self.api("delete", f"/dashboards/{d}").status_code, 200)
        self.assertEqual(self.api("get", "/dashboards").json()["default_dashboard_id"], other)

    # ---- grants API, share targets, audit -------------------------------------------------------------------------------
    def test_replacing_grants_is_audited_as_shared_changed_and_unshared(self):
        d = self.shared_dashboard()
        self.share(d, ("user", self.user_ids[1], "view"), ("role", self.role_b, "view"))
        self.share(d, ("user", self.user_ids[1], "edit"), ("user", self.user_ids[2], "view"))   # change 1, drop role, add 2
        got = self.api("get", f"/dashboards/{d}/grants").json()
        self.assertEqual(sorted((g["grantee_type"], g["access"]) for g in got["grants"]), [("user", "edit"), ("user", "view")])
        self.assertEqual(got["max_grants"], 50)
        self.assertEqual(self.ids_of(self.api("get", "/dashboards").json())[d]["shared_with_count"], 2)
        shared = self.audit_rows("dashboard.shared")
        self.assertEqual([len(r["detail"]["recipients"]) for r in shared], [2, 1])
        changed = self.audit_rows("dashboard.access_changed")
        self.assertEqual((len(changed), changed[0]["detail"]["recipients"][0]["previous_access"]), (1, "view"))
        removed = self.audit_rows("dashboard.unshared")
        self.assertEqual(removed[0]["detail"]["recipients"][0]["type"], "role")
        for row in shared + changed + removed:
            self.assertEqual((row["target_type"], row["target_id"], row["actor_user_id"]), ("dashboard", str(d), self.user_ids[0]))
        before = len(self.audit_rows("dashboard.shared")) + len(changed) + len(removed)
        self.share(d, ("user", self.user_ids[1], "edit"), ("user", self.user_ids[2], "view"))   # no change: no audit noise
        self.assertEqual(len(self.audit_rows("dashboard.shared")) + len(self.audit_rows("dashboard.access_changed"))
                         + len(self.audit_rows("dashboard.unshared")), before)

    def test_grant_validation_and_permission(self):
        d = self.shared_dashboard()
        self.share(d, ("user", self.user_ids[1], "view"), ("user", self.user_ids[1], "edit"), expect=422)    # listed twice
        self.share(d, ("user", self.user_ids[0], "view"), expect=422)                                      # themselves
        with self.conn.cursor() as cur:
            cur.execute("UPDATE users SET status='disabled' WHERE user_id=%s", (self.user_ids[3],))
        self.conn.commit()
        self.share(d, ("user", self.user_ids[3], "view"), expect=422)                                      # disabled
        self.share(d, ("user", 999999999, "view"), expect=422)
        self.share(d, ("role", 999999999, "view"), expect=422)
        self.acting(0)
        for bad in ({"grants": [{"grantee_type": "group", "grantee_id": 1, "access": "view"}]},
                    {"grants": [{"grantee_type": "user", "grantee_id": 1, "access": "owner"}]},
                    {"grants": [{"grantee_type": "user", "grantee_id": 0, "access": "view"}]},
                    {"grants": [], "extra": 1}):
            self.assertEqual(self.api("put", f"/dashboards/{d}/grants", json=bad).status_code, 422)
        self.assertEqual(self.api("get", f"/dashboards/{d}/grants").json()["grants"], [])
        self.acting(0, {"dashboard.view", "dashboard.customize"})                                          # no dashboard.share
        self.assertEqual(self.api("put", f"/dashboards/{d}/grants", json={"grants": []}).status_code, 403)
        self.assertEqual(self.api("get", f"/dashboards/{d}/grants").status_code, 403)
        self.assertEqual(self.api("get", "/dashboards/share-targets").status_code, 403)
        self.recipient(2, {"dashboard.view", "dashboard.customize", "dashboard.share"})                   # not the owner, no access
        self.assertEqual(self.api("get", f"/dashboards/{d}/grants").status_code, 404)

    def test_share_targets_are_a_query_search_of_active_users_and_ordinary_roles_with_minimal_fields(self):
        self.acting(0)                                   # an ordinary owner: no users.manage, no roles.manage
        T = "/dashboards/share-targets"
        for q in (None, "", " ", "a"):                   # nothing is listed without a real query
            body = self.api("get", T, params={"q": q} if q is not None else None).json()
            self.assertEqual(body, {"users": [], "roles": []}, q)
        found = self.api("get", T, params={"q": "Multi 3"}).json()
        mine = [u for u in found["users"] if u["user_id"] in self.user_ids]
        self.assertEqual([u["display_name"] for u in mine], ["Multi 3"])
        self.assertEqual(set(mine[0]), {"user_id", "display_name", "email"})      # nothing else about a person
        loner = self.api("get", T, params={"q": f"loner-{self.suffix}"}).json()["users"]
        self.assertEqual([u["display_name"] for u in loner], ["Loner"])                      # a user in no role at all is found
        self.assertEqual({u["user_id"] for u in self.api("get", T, params={"q": self.suffix}).json()["users"]},
                         {self.user_ids[1], self.user_ids[2], self.user_ids[3]})            # never the caller
        roles = self.api("get", T, params={"q": f"sharing-role-b-{self.suffix}"}).json()["roles"]
        self.assertEqual([(r["role_id"], set(r)) for r in roles], [(self.role_b, {"role_id", "name"})])   # a role the owner does not hold
        self.assertEqual(self.api("get", T, params={"q": "%"}).json(), {"users": [], "roles": []})          # wildcards are literal
        self.assertEqual(self.api("get", T, params={"q": "__"}).json(), {"users": [], "roles": []})
        with self.conn.cursor() as cur:                                                      # disabled people are never offered
            cur.execute("UPDATE users SET status='disabled' WHERE user_id=%s", (self.user_ids[3],))
        self.conn.commit()
        self.assertEqual(self.api("get", T, params={"q": f"loner-{self.suffix}"}).json()["users"], [])
        self.assertEqual(self.api("get", T, params={"q": "x" * 81}).status_code, 422)

    def test_the_administrator_role_is_not_a_share_target_but_administrator_users_are(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Administrator'")
            admin_role = cur.fetchone()["role_id"]
            cur.execute("INSERT INTO user_roles (user_id, role_id) VALUES (%s,%s)", (self.user_ids[1], admin_role))
        self.conn.commit()
        self.acting(0)
        found = self.api("get", "/dashboards/share-targets", params={"q": "Admin"}).json()
        self.assertNotIn(admin_role, [r["role_id"] for r in found["roles"]])
        self.assertNotIn("Administrator", [r["name"] for r in found["roles"]])
        self.assertIn(self.user_ids[1], [u["user_id"] for u in self.api("get", "/dashboards/share-targets", params={"q": self.suffix}).json()["users"]])
        d = self.shared_dashboard()
        self.share(d, ("role", admin_role, "view"), expect=422)               # cannot be granted by id either
        self.share(d, ("user", self.user_ids[1], "view"))                      # an administrator PERSON can

    def test_a_search_never_reveals_role_membership_scope_or_permissions(self):
        self.acting(0)
        body = self.api("get", "/dashboards/share-targets", params={"q": f"multi-dashboard-test-{self.suffix}"}).json()
        self.assertEqual([set(r) for r in body["roles"]], [{"role_id", "name"}])
        self.assertNotIn("member", json.dumps(body).lower())

    def test_a_grant_to_someone_who_was_disabled_later_is_kept_when_left_unchanged(self):
        d = self.shared_dashboard()
        self.share(d, ("user", self.user_ids[1], "view"), ("user", self.user_ids[2], "view"))
        with self.conn.cursor() as cur:
            cur.execute("UPDATE users SET status='disabled' WHERE user_id=%s", (self.user_ids[1],))
        self.conn.commit()
        self.share(d, ("user", self.user_ids[1], "view"), ("user", self.user_ids[2], "edit"))   # list saved again: accepted
        self.share(d, ("user", self.user_ids[1], "edit"), ("user", self.user_ids[2], "edit"), expect=422)   # a change needs an active user

    def test_deleting_a_shared_dashboard_removes_every_grant_and_is_audited(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), ("role", self.role_b))
        self.acting(0)
        self.assertEqual(self.api("delete", f"/dashboards/{d}").status_code, 200)
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboard_grants WHERE dashboard_id=%s", d)[0]["n"], 0)
        self.recipient(1)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)
        row = self.audit_rows("dashboard.deleted")[0]
        self.assertEqual((row["detail"]["dashboard_name"], row["detail"]["recipients"]), ("Shared", 2))

    def test_grants_cascade_when_a_recipient_role_is_deleted(self):
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name, description) VALUES (%s,'test-only') RETURNING role_id", (f"gone-{self.suffix}",))
            gone = cur.fetchone()["role_id"]
        self.conn.commit()
        self.acting(0, self.OWNER | {"roles.manage"})
        d = self.create("Cascade")
        self.share(d, ("user", self.user_ids[1], "view"))
        self.acting(0, self.OWNER | {"roles.manage"})
        self.assertEqual(self.api("put", f"/dashboards/{d}/grants", json={"grants": [
            {"grantee_type": "user", "grantee_id": self.user_ids[1], "access": "view"},
            {"grantee_type": "role", "grantee_id": gone, "access": "view"}]}).status_code, 200)
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM roles WHERE role_id=%s", (gone,))
        self.conn.commit()
        self.acting(0)
        self.assertEqual([g["grantee_type"] for g in self.api("get", f"/dashboards/{d}/grants").json()["grants"]], ["user"])

    # ---- edit sharing and concurrency (3B) --------------------------------------------------------------------------------
    def test_an_editor_saves_with_the_version_they_opened_and_it_is_audited(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        self.recipient(1)
        opened = self.api("get", f"/dashboards/{d}").json()["dashboard"]
        self.assertEqual((opened["access"], opened["version"]), ("edit", 2))      # created at 1, the owner's save made it 2
        saved = self.put_layout(d, self.layout("trends", "alerts"), version=opened["version"]).json()
        self.assertEqual((saved["dashboard"]["version"], saved["dashboard"]["access"]), (3, "edit"))
        self.assertEqual(self.widget_ids(d), ["trends", "alerts"])
        self.acting(0)
        self.assertEqual(self.widget_ids(d), ["trends", "alerts"])               # the owner sees the editor's change
        audit = self.audit_rows("dashboard.edited_by_editor")
        self.assertEqual((len(audit), audit[0]["actor_user_id"], audit[0]["detail"]["owner_user_id"], audit[0]["detail"]["version_before"]),
                         (1, self.user_ids[1], self.user_ids[0], 2))

    def test_an_editor_must_send_a_version_and_a_stale_save_is_refused_without_writing(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        self.recipient(1)
        self.put_layout(d, self.layout("trends"), expect=428)
        v = self.version(d)
        self.acting(0)
        self.put_layout(d, self.layout("overview"), version=v)                    # the owner saves first
        self.recipient(1)
        stale = self.put_layout(d, self.layout("trends"), version=v, expect=409)
        body = stale.json()["detail"]
        self.assertEqual((body["code"], body["current_version"]), ("DASHBOARD_CONFLICT", v + 1))
        self.assertEqual(self.widget_ids(d), ["overview"])                       # the owner's change survived
        self.put_layout(d, self.layout("trends"), version=v + 1)                  # reload, redo, save
        self.assertEqual(self.version(d), v + 2)

    def test_the_owner_is_also_protected_from_overwriting_an_editor(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        v = self.version(d)
        self.recipient(1)
        self.put_layout(d, self.layout("trends"), version=v)
        self.acting(0)
        self.put_layout(d, self.layout("overview"), version=v, expect=409)
        self.put_layout(d, self.layout("overview"), expect=428)                  # shared: even the owner must send the version
        self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=self.layout("overview"),
                                  headers={"If-Match": "abc"}).status_code, 400)
        self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=self.layout("overview"),
                                  headers={"If-Match": f'"{self.version(d)}"'}).status_code, 200)

    def test_two_simultaneous_saves_with_the_same_version_let_exactly_one_win(self):
        import threading
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        v = self.version(d)
        results = []
        # The fixture resolves the caller through one shared override, so race two real HTTP calls as the same editor.
        self.recipient(1)
        out = []
        def worker(widget):
            r = self.api("put", f"/dashboards/{d}/layout", json=self.layout(widget), headers={"If-Match": str(v)})
            out.append(r.status_code)
        threads = [threading.Thread(target=worker, args=(w,)) for w in ("trends", "overview")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(out), [200, 409])
        self.assertEqual(self.version(d), v + 1)

    def test_an_editor_can_change_the_layout_but_nothing_else(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        self.recipient(1, {"dashboard.view", "dashboard.customize", "dashboard.share", "alerts.view"})
        self.assertEqual(self.api("patch", f"/dashboards/{d}", json={"name": "Hijack"}).status_code, 403)
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 403)
        self.assertEqual(self.api("delete", f"/dashboards/{d}").status_code, 403)
        self.assertEqual(self.api("put", f"/dashboards/{d}/grants", json={"grants": []}).status_code, 403)
        self.assertEqual(self.api("get", f"/dashboards/{d}/grants").status_code, 403)
        self.assertEqual(self.db_rows("SELECT name FROM dashboards WHERE dashboard_id=%s", d)[0]["name"], "Shared")

    def test_an_editor_who_cannot_see_everything_is_refused_instead_of_deleting_hidden_content(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        v = self.version(d)
        stored = self.db_rows("SELECT layout_json::text AS j FROM dashboards WHERE dashboard_id=%s", d)[0]["j"]
        self.recipient(1, {"dashboard.view", "dashboard.customize"})              # cannot see the alerts widget
        r = self.put_layout(d, self.layout("overview"), version=v, expect=409)
        self.assertEqual(r.json()["detail"]["code"], "DASHBOARD_HIDDEN_CONTENT")
        self.assertEqual(self.db_rows("SELECT layout_json::text AS j FROM dashboards WHERE dashboard_id=%s", d)[0]["j"], stored)
        self.assertEqual(self.version(d), v)
        self.recipient(1)                                                         # with full visibility the same save works
        self.put_layout(d, self.layout("overview"), version=v)

    def test_hidden_saved_filters_also_block_an_editors_save(self):
        self.acting(0)
        d = self.create("Filtered edit")
        self.save(d, {"version": 2, "theme": "system", "widgets": [], "filters": {"system_type": "HVAC"}})
        self.share(d, ("user", self.user_ids[1], "edit"))
        self.recipient(1, scopes=[Scope(self.building_id, "CCTV")])
        r = self.put_layout(d, {"version": 2, "theme": "system", "widgets": [], "filters": {}}, version=self.version(d), expect=409)
        self.assertEqual(r.json()["detail"]["code"], "DASHBOARD_HIDDEN_CONTENT")

    def test_the_owner_is_protected_too_when_their_own_access_shrank(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        stored = self.db_rows("SELECT layout_json::text AS j, version FROM dashboards WHERE dashboard_id=%s", d)
        self.acting(0, {"dashboard.view", "dashboard.customize", "dashboard.share"})    # alerts.view lost: the Alerts widget is hidden
        r = self.put_layout(d, self.layout("overview"), version=stored[0]["version"], expect=409)
        self.assertEqual(r.json()["detail"]["code"], "DASHBOARD_HIDDEN_CONTENT")
        self.assertEqual(self.db_rows("SELECT layout_json::text AS j, version FROM dashboards WHERE dashboard_id=%s", d), stored)
        self.put_layout(d, self.layout("overview"), expect=428)                          # shared: the version is required first
        rows = self.audit_rows("dashboard.save_rejected_hidden_content")                 # each refusal is audited (and survives the rollback)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["actor_user_id"], rows[0]["detail"]["hidden_widgets"], rows[0]["detail"]["attempted"]),
                         (self.user_ids[0], 1, "layout_save"))
        self.acting(0)                                                                    # with full visibility the same save works
        self.put_layout(d, self.layout("overview"), version=stored[0]["version"])

    def test_the_old_layout_route_refuses_a_save_that_would_drop_hidden_content(self):
        self.acting(0)
        self.assertEqual(self.api("put", "/layout", json=self.layout("overview", "alerts")).status_code, 200)
        before = self.db_rows("SELECT layout_json::text AS j, version FROM dashboards WHERE owner_user_id=%s", self.user_ids[0])
        self.acting(0, {"dashboard.view", "dashboard.customize"})
        r = self.api("put", "/layout", json=self.layout("overview"))
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (409, "DASHBOARD_HIDDEN_CONTENT"))
        self.assertEqual(self.db_rows("SELECT layout_json::text AS j, version FROM dashboards WHERE owner_user_id=%s", self.user_ids[0]), before)
        self.assertEqual([r["detail"]["attempted"] for r in self.audit_rows("dashboard.save_rejected_hidden_content")], ["legacy_layout_save"])

    def test_a_blind_owner_save_on_a_shared_dashboard_is_refused_so_editor_work_is_never_overwritten(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        self.put_layout(d, self.layout("overview"), expect=428)                       # owner, shared, no If-Match
        self.put_layout(d, self.layout("overview"), version=self.version(d))          # with the version it works
        r = self.api("put", "/layout", json=self.layout("overview"))                   # the old route has no version check
        self.assertEqual(r.status_code, 409, r.text)
        solo = self.api("post", "/dashboards", json={"name": f"solo {self.suffix}"}).json()["dashboard"]["dashboard_id"]
        self.put_layout(solo, self.layout("overview"))                                 # an unshared one still accepts a blind save

    def test_share_target_search_is_rate_limited_and_rejects_control_characters(self):
        self.acting(0)
        T = "/dashboards/share-targets"
        self.assertEqual(self.api("get", T, params={"q": "ab\x00cd"}).status_code, 422)
        codes = [self.api("get", T, params={"q": "zz"}).status_code for _ in range(35)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 200)

    def test_an_explicit_reset_is_still_allowed_with_hidden_content(self):
        d = self.shared_dashboard()
        self.acting(0, {"dashboard.view", "dashboard.customize"})
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 200)       # a deliberate, confirmed action, not a silent drop
        self.assertEqual(self.audit_rows("dashboard.reset"), [])                              # unshared: nothing to audit
        self.share(d, ("user", self.user_ids[1], "edit"))
        self.acting(0)
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 200)
        rows = self.audit_rows("dashboard.reset")                                              # shared: audited with before/after counts
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["detail"]["recipients"], rows[0]["detail"]["dashboard_id"]), (1, d))
        self.assertIn("widgets_before", rows[0]["detail"])
        self.assertEqual(self.api("post", f"/dashboards/{d}/reset").status_code, 200)
        self.assertEqual(self.api("post", "/layout/restore-default").status_code, 200)         # the old route is audited too
        self.assertEqual(len(self.audit_rows("dashboard.reset")), 3)

    def test_legacy_layout_routes_stay_the_callers_own_and_bump_the_version(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        v = self.version(d)
        self.acting(0)
        self.assertEqual(self.api("put", "/layout", json=self.layout("trends")).status_code, 409)   # shared: refused, see below
        self.share(d)                                                                   # unshare, then the old route works again
        self.assertEqual(self.api("put", "/layout", json=self.layout("trends")).status_code, 200)
        self.assertEqual(self.version(d), v + 1)
        self.recipient(1)
        legacy = self.api("get", "/layout").json()
        self.assertEqual(legacy["source"], "role_default")                        # never the shared dashboard
        self.assertEqual(self.api("get", "/layout/default").status_code, 200)

    def test_the_old_restore_default_route_never_deletes_a_shared_dashboard(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        self.acting(0)
        self.assertEqual(self.api("post", "/layout/restore-default").status_code, 200)
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboard_grants WHERE dashboard_id=%s", d)[0]["n"], 1)
        self.recipient(1)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 200)    # still open to the recipient
        self.acting(0)
        solo = self.create("Solo")                                                # an unshared single dashboard is still removed, as before
        self.api("delete", f"/dashboards/{d}")
        self.assertEqual(self.api("post", "/layout/restore-default").status_code, 200)
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM dashboards WHERE dashboard_id=%s", solo)[0]["n"], 0)

    def test_an_owner_cannot_silently_drop_content_an_editor_added_and_a_stale_version_is_a_409(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        wide = {"dashboard.view", "dashboard.customize", "alerts.view", "analytics.run"}
        self.acting(1, wide)
        self.put_layout(d, self.layout("overview", "alerts"), version=self.version(d))
        with self.conn.cursor() as cur:   # the editor-added widget (stored directly) is one the owner cannot see
            cur.execute("""UPDATE dashboards SET layout_json = jsonb_set(layout_json,'{widgets}', layout_json->'widgets' ||
                           '[{"widget_id":"equipment_health","instance_id":"equipment_health","x":6,"y":8,"w":6,"h":4,"config":{}}]'::jsonb)
                           WHERE dashboard_id=%s""", (d,))
        self.conn.commit()
        self.acting(0)
        stored = self.db_rows("SELECT layout_json::text AS j FROM dashboards WHERE dashboard_id=%s", d)
        r = self.put_layout(d, self.layout("overview"), version=self.version(d), expect=409)
        self.assertEqual(r.json()["detail"]["code"], "DASHBOARD_HIDDEN_CONTENT")
        self.assertEqual(self.db_rows("SELECT layout_json::text AS j FROM dashboards WHERE dashboard_id=%s", d), stored)
        self.assertEqual(len(self.audit_rows("dashboard.save_rejected_hidden_content")), 1)
        self.assertEqual(self.api("put", f"/dashboards/{d}/layout", json=self.layout("overview"), headers={"If-Match": "9999"}).status_code, 409)

    # ---- administrators and users (D7) ----------------------------------------------------------------------------------
    def test_disabled_owners_keep_their_dashboards_and_deleting_one_reports_and_audits_the_loss(self):
        d = self.shared_dashboard(("user", self.user_ids[1]))
        with self.conn.cursor() as cur:
            cur.execute("UPDATE users SET status='disabled' WHERE user_id=%s", (self.user_ids[0],))
        self.conn.commit()
        self.recipient(1)
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 200)    # a disabled owner's dashboard is still there
        principal = SimpleNamespace(user_id=self.user_ids[2], email="admin@example.test")
        with self.conn.cursor() as cur:
            cur.execute("SELECT email FROM users WHERE user_id=%s", (self.user_ids[0],))
            email = cur.fetchone()["email"]
        summary = admin._user_summary  # the list/detail summary carries the warning counts
        with self.conn.cursor() as cur:
            cur.execute(admin._USER_SELECT + " WHERE u.user_id=%s", (self.user_ids[0],))
            shown = summary(cur, cur.fetchone(), actor_id=self.user_ids[2], active_admin_count=2)
        self.assertEqual((shown["dashboards_owned"], shown["dashboards_shared"]), (1, 1))
        authz = SimpleNamespace(permissions={"*"}, allows_scope=lambda *_: True)
        authz.for_permissions = lambda _codes: authz
        result = admin.delete_user(self.connect, principal, authz, self.user_ids[0], email, "127.0.0.1")
        self.assertEqual((result["removed"]["dashboards"], result["removed"]["dashboards_shared"], result["removed"]["dashboard_shares"]),
                         (1, 1, 1))
        self.assertEqual(self.api("get", f"/dashboards/{d}").status_code, 404)    # cascade
        rows = self.db_rows("SELECT * FROM audit_log WHERE action IN ('user.deleted','dashboard.deleted_with_owner') "
                            "AND target_id IN (%s,%s) ORDER BY audit_id", str(self.user_ids[0]), str(d))
        self.assertEqual(sorted(r["action"] for r in rows), ["dashboard.deleted_with_owner", "user.deleted"])
        self.assertEqual([r["detail"]["removed"]["dashboards"] for r in rows if r["action"] == "user.deleted"], [1])

    # ---- database and migration ------------------------------------------------------------------------------------------
    def test_database_enforces_grant_shape_and_uniqueness(self):
        d = self.shared_dashboard()
        import psycopg2
        statements = (
            ("INSERT INTO dashboard_grants(dashboard_id, access) VALUES (%s,'view')", (d,)),                                   # no grantee
            ("INSERT INTO dashboard_grants(dashboard_id, grantee_user_id, grantee_role_id, access) VALUES (%s,%s,%s,'view')",
             (d, self.user_ids[1], self.role_id)),                                                                              # two grantees
            ("INSERT INTO dashboard_grants(dashboard_id, grantee_user_id, access) VALUES (%s,%s,'owner')", (d, self.user_ids[1])),
            ("UPDATE dashboards SET version=0 WHERE dashboard_id=%s", (d,)),
        )
        with self.conn.cursor() as cur:
            for sql, params in statements:
                cur.execute("SAVEPOINT s")
                with self.assertRaises(psycopg2.errors.Error, msg=sql):
                    cur.execute(sql, params)
                cur.execute("ROLLBACK TO SAVEPOINT s")
            cur.execute("INSERT INTO dashboard_grants(dashboard_id, grantee_user_id, access) VALUES (%s,%s,'view')", (d, self.user_ids[1]))
            cur.execute("SAVEPOINT s")
            with self.assertRaises(psycopg2.errors.UniqueViolation):
                cur.execute("INSERT INTO dashboard_grants(dashboard_id, grantee_user_id, access) VALUES (%s,%s,'edit')", (d, self.user_ids[1]))
            cur.execute("ROLLBACK TO SAVEPOINT s")
        self.conn.rollback()

    def test_migration_030_is_repeatable_changes_no_data_and_seeds_the_share_permission_only_with_customize(self):
        d = self.shared_dashboard(("user", self.user_ids[1]), access="edit")
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name, description) VALUES (%s,'test-only') RETURNING role_id", (f"view-only-{self.suffix}",))
            view_only = cur.fetchone()["role_id"]
            cur.execute("INSERT INTO role_permissions(role_id, permission_code) VALUES (%s,'dashboard.view')", (view_only,))
        self.conn.commit()
        before = self.db_rows("""SELECT (SELECT count(*) FROM dashboards) AS d, (SELECT count(*) FROM dashboard_grants) AS g,
                                        (SELECT md5(string_agg(layout_json::text, '' ORDER BY dashboard_id)) FROM dashboards) AS h,
                                        (SELECT version FROM dashboards WHERE dashboard_id=%s) AS v""", d)
        self.run_migration()
        self.run_migration()
        self.assertEqual(self.db_rows("""SELECT (SELECT count(*) FROM dashboards) AS d, (SELECT count(*) FROM dashboard_grants) AS g,
                                        (SELECT md5(string_agg(layout_json::text, '' ORDER BY dashboard_id)) FROM dashboards) AS h,
                                        (SELECT version FROM dashboards WHERE dashboard_id=%s) AS v""", d), before)
        has = {r["role_id"]: r["n"] for r in self.db_rows(
            "SELECT role_id, count(*) AS n FROM role_permissions WHERE permission_code='dashboard.share' AND role_id = ANY(%s) GROUP BY 1",
            [self.role_id, view_only])}
        self.assertNotIn(view_only, has)                                          # view-only role: no share permission
        self.assertEqual(self.db_rows("SELECT count(*) AS n FROM permissions WHERE permission_code='dashboard.share'")[0]["n"], 1)
        self.assertEqual(self.db_rows("""SELECT count(*) AS n FROM roles r WHERE r.name='Administrator' AND r.is_system
                          AND EXISTS (SELECT 1 FROM role_permissions p WHERE p.role_id=r.role_id AND p.permission_code='dashboard.share')""")[0]["n"], 1)
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM roles WHERE role_id=%s", (view_only,))
        self.conn.commit()


# This class reuses the base fixture only; the Phase 1 tests it inherits are run by their own modules.
for _name in [n for n in dir(base.MultipleDashboardsPostgresTests) if n.startswith("test_")]:
    if _name not in DashboardSharingPostgresTests.__dict__:
        setattr(DashboardSharingPostgresTests, _name, None)


if __name__ == "__main__":
    unittest.main()
