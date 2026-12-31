"""Anzma (vendor) accounts, users.is_vendor (migration 040): only a vendor account may act on one, and they never count as
the client's own administrators."""
from __future__ import annotations

import unittest

import pytest

from app.boxes.db import api as da
from app.boxes.identity.impl import account_flows, admin, rbac
from scripts.create_anzma_accounts import create_vendor_account
from scripts.create_first_admin import FirstAdminError, create_first_admin
from scripts.manage_users import UserAdminError, disable_user, enable_user, reset_password
from tests.unit.test_access_pairing import ADMIN, PRINCIPAL, Cursor, connect, refused
from tests.unit.test_create_first_admin import FakeCursor


class VendorTarget(Cursor):
    """The target is a vendor account and the actor is not: the guard query finds a row."""

    def execute(self, sql, params=()):
        super().execute(sql, params)
        q = " ".join(sql.split())
        if q.startswith("SELECT 1 AS protected"):
            self.rows = [{"protected": 1}]
        elif q.startswith("SELECT user_id,email"):
            self.rows = [{"user_id": 2, "status": "pending", "email": "v@anzma.test", "display_name": "V",
                          "expires_at": None, "created_at": None, "last_login_at": None}]


@pytest.mark.parametrize("call", [
    lambda c: admin.update_user(c, PRINCIPAL, ADMIN, 2, {"email": "mine@x.test"}, None),
    lambda c: admin.update_user(c, PRINCIPAL, ADMIN, 2, {"status": "disabled"}, None),
    lambda c: admin.update_user(c, PRINCIPAL, ADMIN, 2, {"role_ids": []}, None),
    lambda c: admin.delete_user(c, PRINCIPAL, ADMIN, 2, "v@anzma.test", None),
    lambda c: admin.put_user_access(c, PRINCIPAL, ADMIN, 2, [], [], [], None),
    lambda c: account_flows.revoke_invitation(c, PRINCIPAL, ADMIN, 2, None),
    lambda c: account_flows.issue_account_link(c, None, PRINCIPAL, ADMIN, 2, purpose="invite", source_ip=None),
    lambda c: admin.grant_role(c().cursor(), ADMIN, 2, 10),
    lambda c: admin.revoke_role(c().cursor(), ADMIN, 2, 10),
], ids=["email", "disable", "roles", "delete", "access", "invite-revoke", "link", "grant", "revoke"])
def test_client_administrator_cannot_act_on_a_vendor_account(call):
    cur = VendorTarget()
    assert refused(lambda: call(connect(cur))).code == "USER_TARGET_PRIVILEGED"
    assert cur.writes == []


def test_guard_asks_about_both_the_target_and_the_actor():
    seen = []

    class Recorder(Cursor):
        def execute(self, sql, params=()):
            seen.append((" ".join(sql.split()), params))
            super().execute(sql, params)

    assert rbac.target_within_actor(Recorder(), 2, ADMIN)
    sql, params = seen[0]
    assert "t.is_vendor" in sql and "a.is_vendor" in sql and params == (2, ADMIN.user_id)


@pytest.mark.parametrize("vendors_exist", [True, False])
def test_administrator_role_keeps_its_permissions_while_vendor_accounts_exist(vendors_exist):
    class RoleCursor(Cursor):
        def execute(self, sql, params=()):
            super().execute(sql, params)
            q = " ".join(sql.split())
            if q.startswith("SELECT role_id,name,description"):
                self.rows = [{"role_id": 1, "name": "Administrator", "description": "", "is_system": True,
                              "created_at": None, "personal_user_id": None}]
            elif q.startswith("SELECT permission_code FROM role_permissions"):
                self.rows = [{"permission_code": p} for p in ("users.manage", "roles.manage", "incidents.view")]
            elif q.startswith("SELECT building_id,system_type_code FROM role_scopes"):
                self.rows = []
            elif q.startswith("SELECT 1 AS protected") and vendors_exist:
                self.rows = [{"protected": 1}]

    actor = rbac.Authorization(1, "a@x.test", frozenset({"*"}), (rbac.Scope(None, None),))
    cur = RoleCursor()
    call = lambda: admin.update_role(connect(cur), PRINCIPAL, actor, 1,
                                     {"permission_codes": ["users.manage", "roles.manage"]}, [], None)
    if vendors_exist:
        with pytest.raises(admin.IdentityRefusal) as info:
            call()
        assert info.value.code == "SYSTEM_ROLE_PROTECTED" and cur.writes == []
    else:
        call()
        assert any(q.startswith("DELETE FROM role_permissions") for q in cur.writes)


class Scripted:
    def __init__(self, user):
        self.user, self.last, self.executed = user, "", []

    def execute(self, sql, params=None):
        self.last = " ".join(sql.split())
        self.executed.append((self.last, params))

    def fetchone(self):
        if self.last.startswith("SELECT role_id"):
            return {"role_id": 7}
        if self.last.startswith("INSERT INTO users"):
            return {"user_id": 42}
        return self.user

    def fetchall(self):
        return []


class VendorScriptTests(unittest.TestCase):
    def test_emergency_cli_refuses_a_vendor_account(self):
        user = {"user_id": 7, "email": "v@anzma.test", "status": "active", "is_admin": True, "is_vendor": True}
        for call in (lambda c: reset_password(c, email="v@anzma.test", password_hash="h", actor="t"),
                     lambda c: disable_user(c, email="v@anzma.test", actor="t"),
                     lambda c: enable_user(c, email="v@anzma.test", actor="t")):
            cur = Scripted(user)
            with self.assertRaises(UserAdminError):
                call(cur)
            self.assertFalse(any(q.startswith(("UPDATE", "INSERT")) for q, _ in cur.executed))

    def test_creates_a_vendor_administrator_and_never_logs_the_hash(self):
        cur = Scripted(None)
        self.assertEqual(create_vendor_account(cur, email="v@anzma.test", display_name="V", password_hash="HASH",
                                               actor="cli:t"), 42)
        insert = next(q for q, _ in cur.executed if q.startswith("INSERT INTO users"))
        self.assertIn("is_vendor", insert)
        audit = next(p for q, p in cur.executed if q.startswith("INSERT INTO audit_log"))
        self.assertNotIn("HASH", str(audit))
        self.assertTrue(any(q.startswith("INSERT INTO user_roles") for q, _ in cur.executed))

    def test_rerun_leaves_an_existing_vendor_account_unchanged(self):
        cur = Scripted({"is_vendor": True})
        self.assertIsNone(create_vendor_account(cur, email="v@anzma.test", display_name="V", password_hash="h",
                                                actor="cli:t"))
        self.assertFalse(any(q.startswith("INSERT") for q, _ in cur.executed))

    def test_a_client_account_is_never_turned_into_a_vendor_account(self):
        cur = Scripted({"is_vendor": False})
        with self.assertRaises(FirstAdminError):
            create_vendor_account(cur, email="c@x.test", display_name="C", password_hash="h", actor="cli:t")
        self.assertFalse(any(q.startswith(("INSERT", "UPDATE")) for q, _ in cur.executed))


@pytest.mark.parametrize("run", [
    lambda c: create_first_admin(c, email="a@b.co", display_name="A", password_hash="h", actor="t"),
    admin._active_admin_count,
    lambda c: admin._is_admin(c, 1),
    da.administrator_ids,
    lambda c: disable_user(c, email="a@b.co", actor="t"),
], ids=["first-admin", "last-admin-count", "last-admin-target", "ticket-fallback", "cli-last-admin"])
def test_administrator_checks_leave_vendor_accounts_out(run):
    class Any_(FakeCursor):
        def fetchone(self):
            if self._last.startswith("SELECT u.user_id"):
                return {"user_id": 7, "email": "a@b.co", "status": "active", "is_admin": True, "is_vendor": False}
            if self._last.startswith("SELECT EXISTS"):
                return {"is_admin": False}
            if self._last.startswith("SELECT count("):
                return {"n": 0 if "create" in self.mode else 2}
            return super().fetchone()

        def fetchall(self):
            return []

    cur = Any_()
    cur.mode = "create"
    try:
        run(cur)
    except UserAdminError:
        pass
    checks = [q for q in cur.sql() if "Administrator'" in q and q.startswith(("SELECT count", "SELECT EXISTS",
                                                                             "SELECT DISTINCT"))]
    checks += [q for q in cur.sql() if q.startswith("SELECT count(") and q not in checks]
    assert checks and all("NOT u.is_vendor" in q for q in checks)
