"""A permission is held only in the scopes of the roles that grant it (rbac.py module docstring). Every path that hands out access,
or acts on an account, must check the pair, not "holds the permission somewhere" and "holds the scope somewhere" separately."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.boxes.identity.api import Authorization, IdentityRefusal, Scope, rbac
from app.boxes.identity.impl import account_flows, admin

B1, B2 = 1, 2
PRINCIPAL = SimpleNamespace(user_id=1, email="m@x.test")


def manager(view_in: int | None = B1) -> Authorization:
    """users.manage everywhere (the route narrowed to it), incidents.view only in building ``view_in``."""
    everywhere = (Scope(None, None),)
    return Authorization(1, "m@x.test", frozenset({"users.manage", "incidents.view"}), everywhere,
                         permission_scopes={"users.manage": everywhere, "incidents.view": (Scope(view_in, None),)})


ADMIN = Authorization(1, "a@x.test", frozenset({"users.manage", "incidents.view"}), (Scope(None, None),),
                      permission_scopes={c: (Scope(None, None),) for c in ("users.manage", "incidents.view")})


class Cursor:
    """Role 10 = incidents.view in building ``role_building``. ``target`` = the pairs the target account already holds."""

    def __init__(self, role_building=B2, target=()):
        self.role_building, self.target, self.rows, self.writes = role_building, list(target), [], []

    def execute(self, sql, params=()):
        q = " ".join(sql.split())
        if q.startswith(("INSERT", "UPDATE", "DELETE")):
            self.writes.append(q)
        code = {B1: "B1", B2: "B2", None: None}[self.role_building]
        if q.startswith("SELECT DISTINCT rp.permission_code, rs.building_id"):
            self.rows = [{"permission_code": p, "building_id": b, "system_type_code": None} for p, b in self.target]
        elif q.startswith("SELECT DISTINCT rp.permission_code"):
            self.rows = [{"permission_code": p} for p, _ in self.target]
        elif q.startswith("SELECT DISTINCT rs.building_id"):
            self.rows = [{"building_id": b, "system_type_code": None} for _, b in self.target]
        elif q.startswith("SELECT personal_user_id FROM roles"):
            self.rows = [{"personal_user_id": None}]
        elif q.startswith("SELECT role_id,name,is_system,personal_user_id FROM roles"):
            self.rows = [{"role_id": 10, "name": "Viewer", "is_system": False, "personal_user_id": None}] if params[0] else []
        elif q.startswith("SELECT r.role_id,r.name,COALESCE"):
            self.rows = [{"role_id": 10, "name": "Viewer", "permissions": ["incidents.view"]}]
        elif q.startswith("SELECT permission_code FROM role_permissions"):
            self.rows = [{"permission_code": "incidents.view"}]
        elif q.startswith("SELECT permission_code FROM permissions"):
            self.rows = [{"permission_code": p} for p in params[0]]
        elif q.startswith("SELECT b.building_code, rs.system_type_code"):
            self.rows = [{"building_code": code, "system_type_code": None}]
        elif q.startswith("SELECT building_id,system_type_code FROM role_scopes"):
            self.rows = [{"building_id": self.role_building, "system_type_code": None}]
        elif q.startswith("SELECT building_id FROM buildings"):
            self.rows = [{"building_id": {"B1": B1, "B2": B2}[params[0]]}]
        elif q.startswith("SELECT user_id,status FROM users WHERE email"):
            self.rows = []
        elif q.startswith("SELECT user_id"):
            self.rows = [{"user_id": 2, "status": "active", "email": "t@x.test", "display_name": "T", "expires_at": None,
                          "created_at": None, "last_login_at": None}]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def connect(cur):
    conn = SimpleNamespace(cursor=lambda: cur, commit=lambda: None, rollback=lambda: None, close=lambda: None)
    return lambda: conn


def refused(call) -> IdentityRefusal:
    with pytest.raises(IdentityRefusal) as info:
        call()
    assert info.value.status == 403
    return info.value


def test_a_role_is_not_assignable_where_the_permission_is_not_held():
    cur = Cursor(role_building=B2)
    assert refused(lambda: admin._role_permissions_and_scopes(cur, 10, manager())).code == "ROLE_SCOPE_ESCALATION"


def test_a_role_inside_the_pairs_stays_assignable():
    admin._role_permissions_and_scopes(Cursor(role_building=B1), 10, manager())
    admin._role_permissions_and_scopes(Cursor(role_building=None), 10, ADMIN)


def test_an_all_buildings_role_needs_the_permission_in_all_buildings():
    refused(lambda: admin._role_permissions_and_scopes(Cursor(role_building=None), 10, manager()))


def test_user_update_refuses_the_role():
    cur = Cursor(role_building=B2)
    refused(lambda: admin.update_user(connect(cur), PRINCIPAL, manager(), 2, {"role_ids": [10]}, None))
    assert not cur.writes


def test_user_access_refuses_the_role():
    cur = Cursor(role_building=B2)
    refused(lambda: admin.put_user_access(connect(cur), PRINCIPAL, manager(), 2, [10], [], [], None))
    assert not cur.writes


def test_user_access_refuses_a_direct_permission_where_it_is_not_held():
    cur = Cursor()
    scopes = [{"building_code": "B2", "system_type_code": None}]
    error = refused(lambda: admin.put_user_access(connect(cur), PRINCIPAL, manager(), 2, [], ["incidents.view"], scopes, None))
    assert error.code == "ROLE_SCOPE_ESCALATION" and not cur.writes


def test_an_account_holding_a_pair_the_actor_lacks_outranks_them():
    target = [("incidents.view", B2)]
    assert not rbac.target_within_actor(Cursor(target=target), 2, manager())
    assert rbac.target_within_actor(Cursor(target=target), 2, manager(view_in=B2))
    assert rbac.target_within_actor(Cursor(target=target), 2, ADMIN)


def test_invitation_refuses_the_role():
    cur = Cursor(role_building=B2)
    error = refused(lambda: account_flows.create_invitation(
        connect(cur), None, PRINCIPAL, manager(), email="n@x.test", display_name="New", roles=["Viewer"],
        expires_at=None, source_ip=None))
    assert error.code == "ACCOUNT_ROLE_SCOPE_ESCALATION" and not cur.writes


class RoleEdit(Cursor):
    """``update_role`` of role 10; the fake answers reads with the role as it would be after the edit."""

    committed = False

    def execute(self, sql, params=()):
        super().execute(sql, params)
        if " ".join(sql.split()).startswith("SELECT role_id,name,description"):
            self.rows = [{"role_id": 10, "name": "Viewer", "description": None, "is_system": False, "created_at": None,
                          "personal_user_id": None}]


def edit_role(cur, actor, changes):
    conn = connect(cur)()
    conn.commit = lambda: setattr(cur, "committed", True)
    admin.update_role(lambda: conn, PRINCIPAL, actor, 10, changes, changes.get("scopes"), None)


def scopes_of(code):
    return {"scopes": [{"building_code": code, "system_type_code": None}]}


@pytest.mark.parametrize("building, changes", [(B2, {"permission_codes": ["incidents.view"]}), (B2, scopes_of("B2")),
                                               (None, scopes_of(None))])
def test_role_edit_refuses_a_result_the_actor_does_not_hold(building, changes):
    cur = RoleEdit(role_building=building)
    assert refused(lambda: edit_role(cur, manager(), changes)).code == "ROLE_SCOPE_ESCALATION"
    assert not cur.committed


@pytest.mark.parametrize("actor, building, changes", [
    (manager(), B1, scopes_of("B1")), (ADMIN, None, scopes_of(None)),
    (ADMIN, B2, {"permission_codes": ["incidents.view"]}), (manager(), B2, {"name": "Renamed"})])
def test_role_edit_inside_the_pairs_or_without_access_change_is_saved(actor, building, changes):
    cur = RoleEdit(role_building=building)
    edit_role(cur, actor, changes)
    assert cur.committed


def test_user_access_of_a_target_that_outranks_the_actor_is_refused():
    cur = Cursor(target=[("incidents.view", B2)])
    error = refused(lambda: admin.put_user_access(connect(cur), PRINCIPAL, manager(), 2, [], [], [], None))
    assert error.code == "USER_TARGET_PRIVILEGED" and not cur.writes


def test_delete_and_revoke_refuse_a_target_that_outranks_the_actor():
    for call in (lambda c: admin.delete_user(c, PRINCIPAL, manager(), 2, "t@x.test", None),
                 lambda c: account_flows.revoke_invitation(c, PRINCIPAL, manager(), 2, None)):
        cur = Cursor(target=[("incidents.view", B2)])
        assert refused(lambda: call(connect(cur))).code == "USER_TARGET_PRIVILEGED" and not cur.writes


def test_a_role_beyond_the_actors_reach_cannot_be_emptied():
    cur = RoleEdit(role_building=B2)
    assert refused(lambda: edit_role(cur, manager(), {"permission_codes": []})).code == "ROLE_SCOPE_ESCALATION"
    assert not cur.writes and not cur.committed
