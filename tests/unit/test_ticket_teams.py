"""Ticket teams (docs/plans/specs/tickets, task 1). No database: the DB box's team functions are replaced by an in-memory store,
and the Identity box's real role guard runs against a fake cursor that answers its SQL."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import tickets_api
from app.boxes.db import api as da
from app.boxes.identity.api import Authorization, IdentityRefusal, Scope, rbac
from app.boxes.identity.impl import admin as identity_admin
from app.boxes.tickets import api as tickets

BUILDINGS = {"B1": 1, "B2": 2}
SYSTEMS = {"HVAC", "CCTV"}
OPERATOR, VIEWER, ADMIN_ROLE = 10, 11, 12
ALL = (Scope(None, None),)


class Store:
    """Users, roles and teams of one install; ``cursor()`` answers the Identity box's SQL from the same data."""

    def __init__(self):
        self.users = {1: ("Boss", "boss@x.test", "active"), 2: ("Mona", "mona@x.test", "active"),
                      3: ("Sami", "sami@x.test", "active"), 4: ("Gone", "gone@x.test", "disabled")}
        self.roles = {OPERATOR: ("Operator", {"incidents.view", "incidents.resolve"}, [(None, None)]),
                      VIEWER: ("Viewer", {"dashboard.view"}, [(None, None)]),
                      ADMIN_ROLE: ("Administrator", {"incidents.view", "users.manage", "roles.manage"}, [(None, None)])}
        self.user_roles: set[tuple[int, int]] = set()
        self.teams: dict[int, dict] = {}
        self.members: dict[int, set[int]] = {}
        self.rules: dict[int, list[tuple]] = {}
        self.schedules: dict[int, list[tuple]] = {}
        self.audit: list = []
        self.searched: list = []
        self.granted: dict[tuple[int, int], bool] = {}   # team_members.role_granted by (team, user)
        self.statements: list[str] = []

    def cursor(self):
        return Cursor(self)


class Cursor:
    def __init__(self, store):
        self.s, self.rows = store, []

    def execute(self, sql, params=()):
        s, q = self.s, " ".join(sql.split())
        code = {v: k for k, v in BUILDINGS.items()}
        s.statements.append(q)
        if q.startswith("SELECT DISTINCT rp.permission_code, rs.building_id"):
            self.rows = [{"permission_code": p, "building_id": b, "system_type_code": t}
                         for u, r in s.user_roles if u == params[0] for p in s.roles[r][1] for b, t in s.roles[r][2]]
        elif q.startswith("SELECT 1 AS protected FROM users"):
            self.rows = []      # no Anzma accounts here (test_vendor_accounts.py covers them)
        elif q.startswith("SELECT user_id FROM users WHERE user_id=%s"):
            self.rows = [{"user_id": params[0]}] if params[0] in s.users else []
        elif q.startswith("SELECT DISTINCT rp.permission_code"):
            self.rows = [{"permission_code": p} for u, r in s.user_roles if u == params[0] for p in s.roles[r][1]]
        elif q.startswith("SELECT DISTINCT rs.building_id"):
            self.rows = [{"building_id": b, "system_type_code": t}
                         for u, r in s.user_roles if u == params[0] for b, t in s.roles[r][2]]
        elif q.startswith("SELECT name,personal_user_id FROM roles") or q.startswith("SELECT personal_user_id FROM roles"):
            self.rows = [{"name": s.roles[params[0]][0], "personal_user_id": None}] if params[0] in s.roles else []
        elif q.startswith("SELECT role_id,name FROM roles WHERE personal_user_id IS NULL"):
            self.rows = [{"role_id": i, "name": r[0]} for i, r in sorted(s.roles.items(), key=lambda x: x[1][0].lower())]
        elif q.startswith("SELECT permission_code FROM role_permissions"):
            self.rows = [{"permission_code": p} for p in sorted(s.roles[params[0]][1])]
        elif q.startswith("SELECT b.building_code, rs.system_type_code"):
            self.rows = [{"building_code": code.get(b), "system_type_code": t} for b, t in s.roles[params[0]][2]]
        elif q.startswith("SELECT building_id,system_type_code FROM role_scopes"):
            self.rows = [{"building_id": b, "system_type_code": t} for b, t in s.roles[params[0]][2]]
        elif q.startswith("SELECT building_id FROM buildings"):
            self.rows = [{"building_id": BUILDINGS[params[0]]}]
        elif q.startswith("SELECT building_id,building_code,name FROM buildings"):
            self.rows = [{"building_id": i, "building_code": c, "name": c} for c, i in BUILDINGS.items()]
        elif q == "SELECT code FROM system_types ORDER BY code":
            self.rows = [{"code": c} for c in sorted(SYSTEMS)]
        elif q.startswith("SELECT code FROM system_types"):
            self.rows = [{"code": params[0]}]
        elif q.startswith(("SELECT set_config", "SELECT pg_advisory_xact_lock")):
            self.rows = []
        elif q.startswith("INSERT INTO user_roles"):
            key = (params[0], params[1])
            self.rows = [] if key in s.user_roles else [{"user_id": key[0]}]
            s.user_roles.add(key)
        elif q.startswith("DELETE FROM user_roles"):
            key = (params[0], params[1])
            self.rows = [{"user_id": key[0]}] if key in s.user_roles else []
            s.user_roles.discard(key)
        elif q.startswith("SELECT EXISTS (SELECT 1 FROM user_roles"):
            self.rows = [{"is_admin": (params[0], ADMIN_ROLE) in s.user_roles}]
        elif q.startswith("SELECT count(DISTINCT u.user_id)"):
            self.rows = [{"n": len({u for u, r in s.user_roles if r == ADMIN_ROLE})}]
        elif q.startswith("INSERT INTO audit_log"):
            s.audit.append(params)
        else:
            raise AssertionError(f"unexpected SQL: {q}")

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def store(monkeypatch):
    s = Store()

    def team_rows(cur, team_id=None):
        return [dict(t, team_id=i, role_name=s.roles[t["role_id"]][0]) for i, t in sorted(s.teams.items())
                if team_id in (None, i)]

    def insert_team(cur, values):
        i = max(s.teams, default=0) + 1
        s.teams[i], s.members[i], s.rules[i] = dict(values), set(), []
        return i

    def clear_default(cur, keep):
        for i, t in s.teams.items():
            if i != keep:
                t["is_default"] = False

    def delete_team(cur, team_id):
        del s.teams[team_id], s.members[team_id], s.rules[team_id]

    def set_members(cur, team_id, members):
        s.members[team_id] = set(members)
        s.granted.update({(team_id, u): g for u, g in members.items()})

    def pass_on(cur, user_id, role_id):
        heirs = [i for i, t in s.teams.items() if t["role_id"] == role_id and user_id in s.members[i]]
        s.granted.update({(i, user_id): True for i in heirs})
        return bool(heirs)

    def search(cur, pattern, limit):
        s.searched.append((pattern, limit))
        return [{"user_id": 2, "display_name": "Mona", "email": "mona@x.test", "password_hash": "secret", "status": "active"}]

    code = {v: k for k, v in BUILDINGS.items()}
    fakes = {
        "lock_teams": lambda cur: None,
        "team_rows": team_rows,
        "insert_team": insert_team,
        "update_team": lambda cur, i, values: s.teams[i].update(values),
        "delete_team_row": delete_team,
        "team_has_tickets": lambda cur, i: False,
        "clear_default_team": clear_default,
        "team_member_rows": lambda cur, ids: [{"team_id": i, "user_id": u, "role_granted": s.granted.get((i, u), False)}
                                              for i in ids for u in sorted(s.members[i])],
        "set_team_members": set_members,
        "team_rule_rows": lambda cur, ids: [{"team_id": i, "building_id": b, "building_code": code.get(b),
                                             "system_type_code": t, "min_severity": m, "when": w}
                                            for i in ids for b, t, m, w in s.rules[i]],
        "team_schedule_rows": lambda cur, ids: [{"team_id": i, "weekday": d, "working_user_id": w, "outside_user_id": o}
                                                for i in ids for d, w, o in s.schedules.get(i, [])],
        "set_team_schedule": lambda cur, i, slots: s.schedules.__setitem__(i, list(slots)),
        "set_team_rules": lambda cur, i, rules: s.rules.__setitem__(i, list(rules)),
        "team_people": lambda cur, ids: [{"user_id": u, "display_name": s.users[u][0], "email": s.users[u][1],
                                          "active": s.users[u][2] == "active"} for u in ids if u in s.users],
        "building_ids_by_code": lambda cur, codes: {c: BUILDINGS[c] for c in codes if c in BUILDINGS},
        "known_system_codes": lambda cur, codes: SYSTEMS & set(codes),
        "pass_on_role_grant": pass_on,
        "search_active_people": search,
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(da, name, fake, raising=False)
    return s


def actor(*permissions, scopes=ALL, user_id=1):
    return Authorization(user_id, "boss@x.test", frozenset(permissions), scopes)


BOSS = actor("teams.manage", "users.manage", "incidents.view", "incidents.resolve", "dashboard.view")


def team(**over):
    data = {"name": "Mechanical", "role_id": OPERATOR, "urgent_hours": 4, "normal_hours": 24, "low_hours": 72}
    data.update(over)
    return tickets.TeamInput(**data)


def test_adding_member_needs_users_manage(store):
    no_users = actor("teams.manage", "incidents.view", "incidents.resolve")
    with pytest.raises(IdentityRefusal) as refused:
        tickets.save_team(store.cursor(), team(members=[2]), no_users)
    assert refused.value.status == 403 and not store.user_roles


def test_member_gets_team_role(store):
    tickets.save_team(store.cursor(), team(members=[2, 3], on_duty_user_id=3), BOSS)
    assert store.user_roles == {(2, OPERATOR), (3, OPERATOR)}
    assert [p[2] for p in store.audit] == ["user.role_granted", "user.role_granted", "team.created"]


def test_team_cannot_grant_what_the_actor_does_not_hold(store):
    weak = actor("teams.manage", "users.manage")
    with pytest.raises(IdentityRefusal) as refused:
        tickets.save_team(store.cursor(), team(members=[2]), weak)
    assert refused.value.code == "PERMISSION_ESCALATION" and not store.user_roles


def test_cannot_add_an_account_that_outranks_the_actor(store):
    store.user_roles.add((3, ADMIN_ROLE))
    with pytest.raises(IdentityRefusal) as refused:
        tickets.save_team(store.cursor(), team(members=[3]), BOSS)
    assert refused.value.code == "USER_TARGET_PRIVILEGED"


def test_removing_a_member_keeps_the_role_unless_asked(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2, 3]), BOSS)
    tickets.update_team(cur, i, {"members": [3]}, BOSS)
    assert (2, OPERATOR) in store.user_roles and store.members[i] == {3}
    tickets.update_team(cur, i, {"members": []}, BOSS, remove_role=True)
    assert (3, OPERATOR) not in store.user_roles and (2, OPERATOR) in store.user_roles


def test_the_role_stays_while_another_team_needs_it(store):
    cur = store.cursor()
    first = tickets.save_team(cur, team(members=[2]), BOSS)
    tickets.save_team(cur, team(name="Night", members=[2]), BOSS)
    tickets.update_team(cur, first, {"members": []}, BOSS, remove_role=True)
    assert (2, OPERATOR) in store.user_roles


def test_new_authority_role_reaches_the_kept_members(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2]), BOSS)
    with pytest.raises(IdentityRefusal):
        tickets.update_team(cur, i, {"role_id": VIEWER}, actor("teams.manage", "dashboard.view"))
    store.teams[i]["role_id"] = OPERATOR   # the real transaction rolls the row back
    tickets.update_team(cur, i, {"role_id": VIEWER}, BOSS, remove_role=True)
    assert store.user_roles == {(2, VIEWER)}


def test_delete_team_can_remove_the_role(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2]), BOSS)
    tickets.delete_team(cur, i, BOSS, remove_role=True)
    assert not store.teams and not store.user_roles


@pytest.mark.parametrize("who,code", [(("teams.manage", "incidents.view", "incidents.resolve"), "AUTH_FORBIDDEN"),
                                      (("teams.manage", "users.manage"), "PERMISSION_ESCALATION")])
def test_a_team_without_members_still_needs_an_assignable_role(store, who, code):
    cur = store.cursor()
    with pytest.raises(IdentityRefusal) as created:
        tickets.save_team(cur, team(), actor(*who))
    assert created.value.code == code and not store.teams
    i = tickets.save_team(cur, team(role_id=VIEWER), BOSS)
    with pytest.raises(IdentityRefusal) as changed:
        tickets.update_team(cur, i, {"role_id": OPERATOR}, actor(*who))
    assert changed.value.code == code and store.teams[i]["role_id"] == VIEWER


def test_a_role_held_before_joining_is_never_revoked(store):
    cur = store.cursor()
    store.user_roles |= {(2, OPERATOR), (3, OPERATOR)}
    i = tickets.save_team(cur, team(members=[2, 3]), BOSS)
    tickets.update_team(cur, i, {"members": [3]}, BOSS, remove_role=True)
    tickets.delete_team(cur, i, BOSS, remove_role=True)
    assert store.user_roles == {(2, OPERATOR), (3, OPERATOR)}


def test_the_grant_flag_survives_a_resave_and_moves_to_the_team_that_keeps_the_person(store):
    cur = store.cursor()
    first = tickets.save_team(cur, team(members=[2]), BOSS)
    second = tickets.save_team(cur, team(name="Night", members=[2]), BOSS)
    tickets.update_team(cur, first, {"notes": "resaved"}, BOSS)
    tickets.update_team(cur, first, {"members": []}, BOSS, remove_role=True)
    assert (2, OPERATOR) in store.user_roles
    tickets.update_team(cur, second, {"members": []}, BOSS, remove_role=True)
    assert (2, OPERATOR) not in store.user_roles


def test_team_changes_are_audited_with_the_team_and_the_address(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2]), BOSS, source_ip="10.0.0.9")
    tickets.update_team(cur, i, {"notes": "n", "members": []}, BOSS, remove_role=True, source_ip="10.0.0.9")
    tickets.delete_team(cur, i, BOSS, source_ip="10.0.0.9")
    rows = [(p[2], p[3], p[4], json.loads(p[5]), p[6]) for p in store.audit]
    assert [(r[0], r[3]["team_id"], r[4]) for r in rows] == [
        (a, i, "10.0.0.9") for a in ("user.role_granted", "team.created", "user.role_revoked", "team.updated", "team.deleted")]
    assert rows[1][1:3] == ("team", str(i))
    assert rows[3][3]["changed_fields"] == ["members", "notes"]


def test_a_new_authority_is_not_given_to_a_disabled_member(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2, 3]), BOSS)
    store.users[3] = ("Sami", "sami@x.test", "disabled")
    tickets.update_team(cur, i, {"notes": "still editable"}, BOSS)
    with pytest.raises(tickets.TeamError) as refused:
        tickets.update_team(cur, i, {"role_id": VIEWER}, BOSS)
    assert refused.value.code == "TEAM_PERSON_INVALID" and (3, VIEWER) not in store.user_roles
    tickets.update_team(cur, i, {"role_id": VIEWER, "members": [2]}, BOSS)
    assert (2, VIEWER) in store.user_roles and (3, VIEWER) not in store.user_roles


@pytest.mark.parametrize("change", ["update", "delete"])
def test_removing_roles_takes_the_administrator_lock_before_any_account(store, change):
    cur = store.cursor()
    i = tickets.save_team(cur, team(members=[2]), BOSS)
    store.statements.clear()
    if change == "update":
        tickets.update_team(cur, i, {"role_id": VIEWER}, BOSS, remove_role=True)
    else:
        tickets.delete_team(cur, i, BOSS, remove_role=True)
    lock = next(n for n, q in enumerate(store.statements) if "last_administrator_guard" in q)
    first_row_lock = next(n for n, q in enumerate(store.statements) if "FOR UPDATE" in q)
    assert lock < first_row_lock


def test_only_one_default_team(store):
    cur = store.cursor()
    first = tickets.save_team(cur, team(), BOSS)
    assert store.teams[first]["is_default"]   # the first team catches what no rule matches
    second = tickets.save_team(cur, team(name="Other", is_default=True), BOSS)
    assert [store.teams[i]["is_default"] for i in (first, second)] == [False, True]
    with pytest.raises(tickets.TeamError) as off:
        tickets.update_team(cur, second, {"is_default": False}, BOSS)
    with pytest.raises(tickets.TeamError) as gone:
        tickets.delete_team(cur, second, BOSS)
    assert off.value.code == gone.value.code == "DEFAULT_TEAM_REQUIRED"


def test_role_without_resolve_gives_warning(store):
    cur = store.cursor()
    i = tickets.save_team(cur, team(role_id=VIEWER), BOSS)
    saved = next(t for t in tickets.list_teams(cur, BOSS) if t["team_id"] == i)
    assert {w["code"] for w in saved["warnings"]} == {"ROLE_CANNOT_SEE_INCIDENTS", "ROLE_CANNOT_RESOLVE_INCIDENTS"}


def test_role_scope_narrower_than_the_rules_gives_warning(store):
    store.roles[OPERATOR] = ("Operator", {"incidents.view", "incidents.resolve"}, [(1, "HVAC")])
    cur = store.cursor()
    tickets.save_team(cur, team(name="Zz default", role_id=VIEWER), BOSS)   # so the team under test is not the default
    i = tickets.save_team(cur, team(rules=[{"building_code": "B1", "system_type_code": "HVAC", "min_severity": "info"}]), BOSS)
    warnings = lambda: next(t["warnings"] for t in tickets.list_teams(cur, BOSS) if t["team_id"] == i)
    assert warnings() == []
    tickets.update_team(cur, i, {"rules": [{"building_code": "B2", "system_type_code": None, "min_severity": "critical"}]}, BOSS)
    assert [w["code"] for w in warnings()] == ["ROLE_CANNOT_SEE_INCIDENTS"]


def test_the_default_team_is_warned_when_its_role_cannot_see_everything(store):
    store.roles[OPERATOR] = ("Operator", {"incidents.view", "incidents.resolve"}, [(1, None)])
    cur = store.cursor()
    rules = [{"building_code": "B1", "min_severity": "info"}]
    tickets.save_team(cur, team(rules=rules), BOSS)   # the first team is the default: it also catches B2
    tickets.save_team(cur, team(name="Other", rules=rules), BOSS)
    warned = {t["name"]: [w["code"] for w in t["warnings"]] for t in tickets.list_teams(cur, BOSS)}
    assert warned == {"Mechanical": ["ROLE_CANNOT_SEE_INCIDENTS"], "Other": []}


@pytest.mark.parametrize("over", [{"name": "a\x00b"}, {"helps_with": "\x00"}, {"notes": "\x00"},
                                  {"rules": [{"building_code": "\x00", "min_severity": "info"}]},
                                  {"rules": [{"system_type_code": "\x00", "min_severity": "info"}]}])
def test_a_nul_character_is_refused_as_invalid_input(store, over):
    with pytest.raises(tickets.TeamError) as refused:
        tickets.save_team(store.cursor(), team(**over), BOSS)
    assert refused.value.status == 422 and not store.teams
    with pytest.raises(tickets.TeamError) as searched:
        tickets.search_people(store.cursor(), "a\x00b", BOSS)
    assert searched.value.status == 422


def test_a_restricted_manager_stays_inside_their_building(store):
    cur = store.cursor()
    other = tickets.save_team(cur, team(name="B2 team", rules=[{"building_code": "B2", "min_severity": "info"}]), BOSS)
    store.roles[OPERATOR] = ("Operator", {"incidents.view", "incidents.resolve"}, [(1, None)])
    local = actor("teams.manage", "users.manage", "incidents.view", "incidents.resolve", scopes=(Scope(1, None),))
    mine = tickets.save_team(cur, team(name="B1 team", rules=[{"building_code": "B1", "min_severity": "info"}]), local)
    assert [t["team_id"] for t in tickets.list_teams(cur, local)] == [mine]
    for call in (lambda: tickets.update_team(cur, other, {"name": "x"}, local), lambda: tickets.delete_team(cur, other, local)):
        with pytest.raises(tickets.TeamError) as hidden:
            call()
        assert hidden.value.status == 404
    for outside in ({"rules": [{"building_code": "B2", "min_severity": "info"}]}, {"rules": []}, {"is_default": True}):
        with pytest.raises(tickets.TeamError) as refused:
            tickets.update_team(cur, mine, outside, local)
        assert refused.value.status == 403


@pytest.mark.parametrize("over", [
    {"name": "  "}, {"urgent_hours": 0}, {"role_id": 999}, {"members": [99]}, {"members": [4]}, {"leader_user_id": 4},
    {"members": [2], "on_duty_user_id": 3}, {"members": [2, 2]},
    {"rules": [{"building_code": "NOPE", "min_severity": "info"}]},
    {"rules": [{"system_type_code": "NOPE", "min_severity": "info"}]},
    {"rules": [{"min_severity": "loud"}]},
    {"rules": [{"min_severity": "info"}, {"min_severity": "critical"}]},
])
def test_bad_team_is_refused_and_nothing_is_written(store, over):
    with pytest.raises(tickets.TeamError) as refused:
        tickets.save_team(store.cursor(), team(**over), BOSS)
    assert refused.value.status == 422 and not store.teams and not store.user_roles


def test_team_functions_deny_without_the_permission(store):
    nobody = actor("dashboard.view")
    for call in (lambda: tickets.save_team(store.cursor(), team(), nobody), lambda: tickets.list_teams(store.cursor(), nobody),
                 lambda: tickets.delete_team(store.cursor(), 1, nobody),
                 lambda: tickets.search_people(store.cursor(), "mo", nobody)):
        with pytest.raises(tickets.TeamError) as refused:
            call()
        assert refused.value.status == 403


def test_people_search_needs_team_management(store):
    with pytest.raises(tickets.TeamError) as refused:
        tickets.search_people(store.cursor(), "mo", actor("tickets.create"))
    assert refused.value.status == 403 and not store.searched


def test_people_search_returns_only_name_and_email(store):
    found = tickets.search_people(store.cursor(), "  a%_\\ ", actor("teams.manage"))
    assert found == [{"user_id": 2, "name": "Mona", "email": "mona@x.test"}]
    assert store.searched == [("%a\\%\\_\\\\%", 10)]
    for short in ("", "a", "  a  ", "x" * 255):
        with pytest.raises(tickets.TeamError) as refused:
            tickets.search_people(store.cursor(), short, BOSS)
        assert refused.value.status == 422


def test_a_team_manager_reads_role_names_and_nothing_else(store):
    http, _ = client(store, actor("teams.manage"))
    assert http.get("/teams/roles").json()["items"] == [
        {"role_id": ADMIN_ROLE, "name": "Administrator"}, {"role_id": OPERATOR, "name": "Operator"}, {"role_id": VIEWER, "name": "Viewer"}]
    http, _ = client(store, actor("tickets.create"))
    assert http.get("/teams/roles").status_code == 403
    assert rbac.route_permission("GET", "/teams/roles") == "teams.manage"


def test_team_options_are_the_buildings_and_systems_inside_the_callers_scope(store):
    http, _ = client(store, actor("teams.manage", scopes=(Scope(1, "HVAC"),)))
    assert http.get("/teams/options").json() == {
        "buildings": [{"building_id": 1, "building_code": "B1", "name": "B1"}], "system_types": [{"code": "HVAC"}]}
    http, _ = client(store, actor("tickets.create", "users.manage"))
    assert http.get("/teams/options").status_code == 403
    assert rbac.route_permission("GET", "/teams/options") == "teams.manage"


def test_route_permissions():
    assert rbac.route_permission("GET", "/teams") == "teams.manage"
    assert rbac.route_permission("POST", "/teams") == "teams.manage"
    assert rbac.route_permission("PATCH", "/teams/3") == "teams.manage"
    assert rbac.route_permission("DELETE", "/teams/3") == "teams.manage"
    assert rbac.route_permission("GET", "/teams/people") == "teams.manage"
    assert rbac.route_permission("PUT", "/teams/3") is rbac.UNMAPPED


class Connection:
    def __init__(self, store):
        self.store, self.log = store, []

    def cursor(self):
        return self.store.cursor()

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")

    def close(self):
        self.log.append("close")


def client(store, authz, kind="user"):
    conn = Connection(store)

    class Db:
        def connection(self):
            return conn

    app = FastAPI()

    @app.middleware("http")
    async def signed_in(request: Request, call_next):
        if kind:
            request.state.principal = type("P", (), {"kind": kind, "user_id": 1, "email": "boss@x.test"})()
            request.state.authorization = authz
        return await call_next(request)

    app.include_router(tickets_api.create_router(Db()))
    return TestClient(app), conn


def body(**over):
    return {"name": "Mechanical", "role_id": VIEWER, "urgent_hours": 4, "normal_hours": 24, "low_hours": 72, **over}


def test_routes_create_update_list_delete(store):
    http, conn = client(store, BOSS)
    created = http.post("/teams", json=body(members=[2]))
    assert created.status_code == 201, created.text
    assert created.json()["warnings"] and created.json()["members"] == [{"user_id": 2, "name": "Mona", "email": "mona@x.test"}]
    assert conn.log == ["commit", "close"]
    patched = http.patch("/teams/1", json={"notes": "night shift"})
    assert patched.status_code == 200 and patched.json()["name"] == "Mechanical" and patched.json()["members"]
    assert http.get("/teams").json()["total"] == 1
    assert http.get("/teams/people", params={"q": "mo"}).json()["items"][0]["name"] == "Mona"
    assert http.get("/teams/people", params={"q": "m"}).status_code == 422
    assert http.patch("/teams/9", json={}).status_code == 404
    assert http.patch("/teams/1", json={"name": None}).status_code == 422
    assert http.delete("/teams/1", params={"remove_role": "true"}).status_code == 200 and not store.user_roles


@pytest.mark.parametrize("over", [{"members": [2**70]}, {"role_id": 2**70}, {"leader_user_id": 0}])
def test_routes_refuse_ids_the_database_cannot_hold(store, over):
    http, conn = client(store, BOSS)
    assert http.post("/teams", json=body(**over)).status_code == 422 and not conn.log


def test_routes_roll_back_a_refused_role_grant(store):
    http, conn = client(store, actor("teams.manage", "dashboard.view"))
    refused = http.post("/teams", json=body(members=[2]))
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "AUTH_FORBIDDEN"
    assert conn.log == ["rollback", "close"]


@pytest.mark.parametrize("kind", [None, "service"])
def test_routes_deny_without_a_signed_in_user(store, kind):
    http, _ = client(store, BOSS, kind)
    assert http.get("/teams").status_code == 403
    assert http.post("/teams", json=body()).status_code == 403
    assert http.get("/teams/people", params={"q": "mo"}).status_code == 403


def test_migration_grants_the_administrator_and_records_itself():
    sql = (Path(__file__).resolve().parents[2] / "db" / "migrations" / "036_tickets.sql").read_text(encoding="utf-8")
    for needed in ("'teams.manage'", "'tickets.create'", "'tickets.view'", "r.name = 'Administrator'",
                   "VALUES ('036_tickets')", "ON teams ((true)) WHERE is_default", "'incidents.view'",
                   "r.name IN ('Operation','Maintenance','Technical')", "role_granted    BOOLEAN NOT NULL DEFAULT false"):
        assert needed in sql, needed
    assert "DROP TABLE" not in sql.split("-- Manual rollback")[0]


def test_deleting_a_role_a_team_uses_is_refused_not_a_server_error():
    class Violation(Exception):
        pgcode = "23503"

    class Cur:
        def execute(self, sql, params=()):
            if sql.startswith("DELETE FROM roles"):
                raise Violation()
            self.row = {"role_id": 10, "name": "Operator", "is_system": False, "personal_user_id": None, "assigned": False}

        def fetchone(self):
            return self.row

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Conn:
        def cursor(self):
            return Cur()

        def rollback(self):
            pass

        def close(self):
            pass

    with pytest.raises(IdentityRefusal) as refused:
        identity_admin.delete_role(Conn, actor("roles.manage"), 10, None)
    assert (refused.value.status, refused.value.code) == (409, "ROLE_IN_USE")
