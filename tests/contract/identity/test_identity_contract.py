"""Contract of the Identity box (api.py): the real implementation over a scripted fake connection (no database, no network) and
the fake in tests/fakes/identity.py. Pins what the shell and the other boxes rely on: the Protocol shape, plain-data health,
the per-request scope decision with its audit row (granted, denied, hidden, unavailable, no driver text), the Socket.IO checks,
the scope lookups moved from the DB box, the HTTP middleware that maps decisions to 401/403/404/503, and that the box reaches
the database only through the DB box api. Ahmed's modules (auth_service, rbac, tokens, passwords, mail) keep their own tests."""
import ast
import asyncio
from datetime import datetime, timedelta, timezone
import inspect
import json
import sys
from pathlib import Path
from unittest import mock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import auth_middleware  # noqa: E402  (the HTTP edge of this box)
from app.boxes.db.api import DbUnavailable  # noqa: E402
from app.boxes.identity import api  # noqa: E402
from app.boxes.identity.impl import rbac  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

SECRET = "hunter2"
USER = api.Principal("user", 1, "u@example.test", "U", 5)
SERVICE = api.SERVICE_PRINCIPAL
TABLES = ("users", "user_sessions", "roles", "user_roles", "role_permissions", "role_scopes", "audit_log")
KNOWN = {"KNOWN": 8, "OWN": 7}
BOX = "app.boxes.identity.impl.box"


class Cursor:
    """Answers the statements the scope check issues; ``grants`` = (permission, building_id, system) rows of one role."""

    def __init__(self, grants, fail=None):
        self.grants, self.audit, self.fail, self._one, self._all = grants, [], fail, None, []

    def execute(self, query, params=None):
        if self.fail is not None:
            raise self.fail
        self._one, self._all = None, []
        if "SELECT DISTINCT p.permission_code" in query:
            self._all = [{"permission_code": p, "scope_id": 1, "building_id": b, "system_type_code": s,
                          "email": "u@example.test", "role_name": "R"} for p, b, s in self.grants]
        elif "INSERT INTO audit_log" in query:
            self.audit.append(params)
        elif "SELECT building_id FROM buildings" in query:
            self._one = {"building_id": KNOWN[params[0]]} if params[0] in KNOWN else None

    def fetchall(self):
        return self._all

    def fetchone(self):
        return self._one

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Conn:
    def __init__(self, cursor):
        self.cur, self.commits = cursor, 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def real(db=None, auth_disabled=False):
    return api.identity_box(auth_disabled, db or FakeDb(rows=[{t: "x" for t in TABLES}]))


def decide(grants, method="GET", path="/dashboard/filters", query=None, body=None, fail=None, box=None):
    cur = Cursor(grants, fail)

    async def read_json():
        return body or {}

    with mock.patch(f"{BOX}.da.connect", return_value=Conn(cur)):
        decision = asyncio.run((box or real()).authorize_request(
            USER, method=method, path=path, query_params=query or {}, client_ip="10.0.0.1", read_json=read_json))
    return decision, cur


def audited(cur):
    """(action, target, detail as dict, source ip) of each audit_log insert."""
    return [(p[2], p[3], json.loads(p[4]), p[5]) for p in cur.audit]


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "3.3.0"   # 3.3.0 (2026-12-13): change_password added (MINOR); 3.2.0 (2026-12-13): Scope.building_code added, display only (MINOR); 3.1.0 (2026-12-13): admin_list_audit gained the optional exclude_actions (MINOR); 2.0.0 (step 12): R3-3 names removed (MAJOR); 2.1.0 (step 22c): building_id added; 3.0.0 (step 22d): handlers moved into the box, re-exports removed (MAJOR)
    names = ("resolve_principal", "token_from_authorization", "service_route_allowed", "validate_security", "require_service_token",
             "authorize_request", "alert_delivery_decision", "authenticate_socket", "load_socket_authorization",
             "building_codes", "building_id", "restrict_filter_options", "health")
    shape = {n: list(inspect.signature(getattr(api.IdentityAPI, n)).parameters) for n in names}
    assert shape["authorize_request"] == ["self", "principal", "method", "path", "query_params", "client_ip", "read_json"]
    assert shape["alert_delivery_decision"] == ["self", "principal", "building_id", "system_code"]
    assert shape["authenticate_socket"] == ["self", "auth", "cookie_header"] and shape["building_codes"] == ["self", "building_ids"]
    assert shape["building_id"] == ["self", "building_code"]
    flows = ("login_retry_after", "login", "cookie_secure", "session_max_age", "revoke_session", "account_link_retry_after",
             "accept_account_token", "request_password_reset", "send_password_reset_email", "admin_create_invitation",
             "admin_issue_account_link", "admin_revoke_invitation", "admin_list_permissions", "admin_list_roles", "admin_create_role",
             "admin_update_role", "admin_delete_role", "admin_scope_options", "admin_get_user_access", "admin_put_user_access",
             "admin_list_users", "admin_get_user", "admin_update_user", "admin_delete_user", "admin_list_audit",
             "change_password")
    shape = {n: list(inspect.signature(getattr(api.IdentityAPI, n)).parameters) for n in flows}
    assert shape["login"] == ["self", "email", "password", "source_ip", "user_agent"]
    assert shape["admin_update_role"] == ["self", "principal", "authorization", "role_id", "changes", "scopes", "source_ip"]
    assert shape["admin_put_user_access"] == ["self", "principal", "authorization", "user_id", "role_ids", "permission_codes", "scopes", "source_ip"]
    assert shape["change_password"] == ["self", "principal", "current_password", "new_password", "source_ip"]
    assert shape["request_password_reset"] == ["self", "email", "source_ip"]
    assert shape["admin_list_audit"] == ["self", "action", "actor_user_id", "target_type", "target_id", "occurred_after",
                                         "occurred_before", "limit", "offset", "exclude_actions"]
    assert inspect.signature(api.IdentityAPI.admin_list_audit).parameters["exclude_actions"].default is None
    refusal = api.IdentityRefusal(429, "X", "m", 9)
    assert (refusal.status, refusal.code, refusal.message, refusal.retry_after) == (429, "X", "m", 9) and isinstance(refusal, api.IdentityError)
    assert issubclass(api.AuthBackendUnavailable, api.IdentityError) and issubclass(api.AuthBackendUnavailable, RuntimeError)
    assert api.AuthBackendUnavailable.retryable and api.AuthorizationUnavailable.code == "AUTHZ_UNAVAILABLE"


@pytest.mark.parametrize("box", [real(), FakeIdentity()])
def test_health_is_plain_data_and_never_raises(box):
    h = box.health()
    assert isinstance(h, dict) and (h["box"], h["status"], h["contract_version"]) == ("identity", "ok", "3.3.0")
    assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


def test_health_down_names_the_failure_type_only():
    h = real(FakeDb(down=True)).health()
    assert h["status"] == "down" and h["checks"][0]["message"] == "DbUnavailable"
    h = real(FakeDb(rows=[{**{t: "x" for t in TABLES}, "audit_log": None}])).health()
    assert h["status"] == "down" and h["checks"][0]["message"] == "required tables missing"


def test_the_fake_has_every_method_of_the_protocol():
    for name in vars(api.IdentityAPI):
        if not name.startswith("_") and callable(getattr(api.IdentityAPI, name)):
            assert callable(getattr(FakeIdentity(), name)), name


# ---- the scope decision (moved from the main.py middleware) and its audit row ----
def test_granted_request_writes_one_granted_audit_row():
    d, cur = decide([("dashboard.view", None, None)])
    assert d.denied is None and not d.hidden and d.authorization.allows("dashboard.view")
    assert [(a, t, x["method"], ip) for a, t, x, ip in audited(cur)] == [
        ("api.access_granted", "/dashboard/filters", "GET", "10.0.0.1")]


def test_missing_permission_is_denied_and_audited():
    d, cur = decide([("chat.use", None, None)])
    assert d.denied and not d.hidden and [a for a, *_ in audited(cur)] == ["api.access_denied"]


def test_unmapped_route_is_denied_and_audited():
    d, cur = decide([("dashboard.view", None, None)], path="/no/such/route")
    assert d.denied and audited(cur)[0][0] == "api.access_denied" and audited(cur)[0][2]["permission"] == "unmapped"


def test_restricted_user_cannot_tell_an_unknown_building_from_one_it_may_not_see():
    grants = [("sources.view", 7, None)]
    unknown, _ = decide(grants, path="/api/v1/freshness", query={"building_code": "NOPE"})
    other, _ = decide(grants, path="/api/v1/freshness", query={"building_code": "KNOWN"})
    own, _ = decide(grants, path="/api/v1/freshness", query={"building_code": "OWN"})
    assert unknown.denied == other.denied == "The requested data scope is not available to this account."
    assert own.denied is None


def test_all_buildings_user_reaches_the_handler_for_an_unknown_building():
    d, _ = decide([("sources.view", None, None)], path="/api/v1/freshness", query={"building_code": "NOPE"})
    assert d.denied is None


def test_chat_body_selects_the_systems_the_handler_may_read():
    d, _ = decide([("chat.use", 8, "CCTV")], method="POST", path="/chat",
                  body={"message": "which devices were offline", "building_code": "KNOWN"})
    assert d.denied is None and d.rbac_systems == ["CCTV"]


def test_analytics_body_building_outside_the_users_scope_is_denied_at_the_gateway():
    # R3-3 (step 12): the removed 016 grants check is covered here, before any analytics code runs.
    body = {"analysis": "devices.offline_frequency", "start_date": "2026-11-01", "end_date": "2026-11-02"}
    other, _ = decide([("analytics.run", 7, "CCTV")], method="POST", path="/api/v1/analytics/execute",
                      body={**body, "building_code": "KNOWN"})
    own, _ = decide([("analytics.run", 7, "CCTV")], method="POST", path="/api/v1/analytics/execute",
                    body={**body, "building_code": "OWN"})
    none_granted, _ = decide([], method="POST", path="/api/v1/analytics/execute", body={**body, "building_code": "OWN"})
    assert other.denied and not own.denied and none_granted.denied


def test_lookup_failure_is_unavailable_without_driver_text():
    with pytest.raises(api.AuthorizationUnavailable) as e:
        decide([("dashboard.view", None, None)], fail=DbUnavailable(f"password={SECRET}"))
    assert SECRET not in str(e.value) and e.value.message == "Authorization could not be verified. Try again shortly."


# ---- sockets and scope lookups ----
def test_alert_delivery_decisions():
    box = real()
    assert box.alert_delivery_decision(None, 8, "CCTV") == "allow"
    assert real(auth_disabled=True).alert_delivery_decision(USER, 8, "CCTV") == "allow"
    assert box.alert_delivery_decision(SERVICE, 8, "CCTV") == "revoke"
    authz = rbac.Authorization(1, "u@x", frozenset({"alerts.view"}), (rbac.Scope(8, "CCTV"),))
    with mock.patch.object(box, "load_socket_authorization", return_value=authz):
        assert [box.alert_delivery_decision(USER, b, s) for b, s in ((8, "CCTV"), (8, "HVAC"), (9, "CCTV"))] == [
            "allow", "scope", "scope"]
    with mock.patch.object(box, "load_socket_authorization", return_value=None):
        assert box.alert_delivery_decision(USER, 8, "CCTV") == "revoke"
    with mock.patch.object(box, "load_socket_authorization", side_effect=RuntimeError(SECRET)):
        assert box.alert_delivery_decision(USER, 8, "CCTV") == "unavailable"


def test_socket_connection_needs_a_live_user_session():
    box = real()
    live = rbac.Authorization(1, "u@x", frozenset({"alerts.view"}), (rbac.Scope(None, None),))
    connect = lambda: asyncio.run(box.authenticate_socket({"token": "t"}, None))  # noqa: E731
    with mock.patch.object(box, "resolve_principal", return_value=USER), \
            mock.patch.object(box, "load_socket_authorization", return_value=live):
        assert connect() == USER
    with mock.patch.object(box, "resolve_principal", return_value=SERVICE):
        assert connect() is None
    with mock.patch.object(box, "resolve_principal", side_effect=api.AuthBackendUnavailable("x")):
        assert connect() is None
    with mock.patch.object(box, "resolve_principal", return_value=USER), \
            mock.patch.object(box, "load_socket_authorization", return_value=None):
        assert connect() is None


def test_building_codes_come_through_the_db_box_api():
    with mock.patch(f"{BOX}.da.get_building_codes", return_value=["B-A"]) as read:
        assert real().building_codes((11,)) == ["B-A"]
    read.assert_called_once_with((11,))


def test_building_id_comes_through_the_db_box_api_and_keeps_its_errors():
    with mock.patch(f"{BOX}.da.get_building_id", return_value=11) as read:
        assert real().building_id("B-A") == 11
    read.assert_called_once_with("B-A")
    with mock.patch(f"{BOX}.da.get_building_id", return_value=None):
        assert real().building_id("NOPE") is None
    with mock.patch(f"{BOX}.da.get_building_id", side_effect=RuntimeError("db down")):
        with pytest.raises(RuntimeError):
            real().building_id("B-A")


def test_token_and_service_route_helpers():
    box = real()
    assert box.token_from_authorization("Bearer abc") == "abc" and box.token_from_authorization("Basic abc") is None
    assert box.service_route_allowed("post", "/events") and not box.service_route_allowed("GET", "/alerts")


def test_the_box_reaches_the_database_only_through_the_db_box_api():
    for name in ("box.py", "security.py", "rbac.py", "auth_service.py"):
        tree = ast.parse((Path(api.__file__).parent / "impl" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            else:
                continue
            assert not [m for m in mods if m.split(".")[0] in ("psycopg", "psycopg2") or m.startswith("app.boxes.db.impl")], name


# ---- the HTTP edge: same statuses and bodies as the old middleware ----
def _client(box):
    app = FastAPI()
    app.middleware("http")(auth_middleware.create_middleware(box))

    @app.get("/probe")
    def probe(request: Request):
        return {"authz": getattr(request.state, "authorization", None) is not None,
                "systems": getattr(request.state, "rbac_systems", None)}

    @app.post("/events")
    def events():
        return {"ok": True}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return TestClient(app)


def test_wire_status_codes_and_bodies():
    fake = FakeIdentity(principals={"user-token": USER, "svc": SERVICE})
    c = _client(fake)
    r = c.get("/probe")
    assert (r.status_code, r.json()["detail"]["code"], r.headers["www-authenticate"]) == (401, "AUTH_MISSING", "Bearer")
    r = c.get("/probe", headers={"Authorization": "Bearer nope"})
    assert (r.status_code, r.json()["detail"]["code"]) == (401, "AUTH_INVALID")
    assert c.get("/health").status_code == 200                                    # public
    r = c.get("/probe", headers={"Authorization": "Bearer svc"})
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "SERVICE_AUTH_NOT_ALLOWED")
    assert c.post("/events", headers={"Authorization": "Bearer svc"}).status_code == 200
    r = _client(FakeIdentity(backend_down=True)).get("/probe", headers={"Authorization": "Bearer x"})
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "AUTH_UNAVAILABLE")
    r = _client(FakeIdentity(principals={"t": USER}, authz_down=True)).get("/probe", headers={"Authorization": "Bearer t"})
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "AUTHZ_UNAVAILABLE")


def test_wire_granted_denied_and_hidden():
    authz = rbac.Authorization(1, "u@x", frozenset({"dashboard.view"}), (rbac.Scope(None, None),))
    granted = FakeIdentity(principals={"t": USER}, decisions={"/probe": api.AccessDecision(None, False, authz, ["CCTV"])})
    ok = _client(granted).get("/probe", headers={"Authorization": "Bearer t"})
    assert ok.status_code == 200 and ok.json() == {"authz": True, "systems": ["CCTV"]}
    for denied, hidden, status, code in (("no", False, 403, "AUTH_FORBIDDEN"), ("gone", True, 404, "RESOURCE_NOT_FOUND")):
        box = FakeIdentity(principals={"t": USER}, decisions={"/probe": api.AccessDecision(denied, hidden, None, None)})
        r = _client(box).get("/probe", headers={"Authorization": "Bearer t"})
        assert r.status_code == status and r.json()["detail"]["code"] == code
        assert r.json()["detail"]["message"] == ("The requested record was not found." if hidden else "no")


def test_auth_disabled_skips_every_check():
    assert _client(FakeIdentity(auth_disabled=True)).get("/probe").status_code == 200


def test_shell_builds_the_identity_box_and_reports_its_health():
    from app.shell import container as shell
    from fakes.config import FakeConfig
    from fakes.model import FakeModel
    rows = [{t: "x" for t in TABLES}]
    c = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(rows=rows), "model": FakeModel()})
    assert c.identity.health()["box"] == "identity" and c.health()["identity"].status == "ok"
    down = shell.build_container(overrides={"config": FakeConfig(), "db": FakeDb(), "model": FakeModel(),
                                            "identity": FakeIdentity(down=True)})
    assert down.health()["identity"].status == "down"


# ---- step 22d: account flows and administration moved into the box; the routers are thin and Container-injected ----
class Tx:
    """A scripted connection: ``rows`` answers fetchone in order, ``fail`` raises when an SQL text contains the key; counts commit / rollback / close."""

    def __init__(self, rows=(), fail=None):
        self.rows, self.fail, self.sql, self.commits, self.rollbacks, self.closed = list(rows), fail or {}, [], 0, 0, False

    def cursor(self):
        return self

    def execute(self, query, params=None):
        self.sql.append(" ".join(query.split()))
        for key, exc in self.fail.items():
            if key in query:
                raise exc

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        return []

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def admin_box(tx=None, down=False):
    opened = []

    def connect():
        if down:
            raise api.AuthBackendUnavailable("database unavailable")
        opened.append(tx)
        return tx

    return api.identity_box(False, FakeDb(), connect=connect), opened


def refusal_of(call):
    with pytest.raises(api.IdentityRefusal) as e:
        call()
    return e.value.status, e.value.code, e.value.message


ADMIN = api.Principal("user", 9, "admin@example.test", "Admin", 1)


def test_admin_checks_before_the_connection_are_refusals_with_the_old_texts():
    box, opened = admin_box(Tx())
    assert refusal_of(lambda: box.admin_create_role(ADMIN, "   ", None, None)) == (422, "ROLE_NAME_INVALID", "Role name must not be blank.")
    assert refusal_of(lambda: box.admin_update_role(ADMIN, None, 1, {}, [], None))[:2] == (422, "ROLE_UPDATE_EMPTY")
    assert refusal_of(lambda: box.admin_update_user(ADMIN, None, 1, {}, None))[:2] == (422, "USER_UPDATE_EMPTY")
    assert refusal_of(lambda: box.admin_list_users(ADMIN, None, "nope", 50, 0)) == (422, "USER_STATUS_INVALID", "Choose pending, active, or disabled.")
    assert refusal_of(lambda: box.admin_put_user_access(ADMIN, None, 1, [2, 2], [], [], None))[:2] == (422, "USER_ROLES_INVALID")
    later = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert refusal_of(lambda: box.admin_list_audit(None, None, None, None, later, later - timedelta(days=1), 50, 0))[:2] == (422, "AUDIT_FILTER_INVALID")
    assert refusal_of(lambda: box.admin_create_invitation(ADMIN, None, email="bad", display_name="x", roles=["a"], expires_at=None,
                                                          source_ip=None))[:2] == (422, "ACCOUNT_INVITE_INVALID")
    assert opened == []


def test_an_unreachable_database_is_a_503_without_driver_text():
    box, _ = admin_box(down=True)
    assert refusal_of(box.admin_list_roles) == (503, "ADMIN_DATABASE_UNAVAILABLE", "The administration database is unavailable.")
    assert refusal_of(lambda: box.accept_account_token(token="A" * 43, password="x", purpose="invite", source_ip=None)) == (
        503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    assert refusal_of(lambda: box.login(email="a@b.c", password="x", source_ip=None, user_agent=None))[:2] == (503, "AUTH_UNAVAILABLE")
    assert box.revoke_session("A" * 43) is False                              # sign-out never raises


def test_a_refusal_inside_a_transaction_closes_without_commit_or_rollback_like_the_old_handlers():
    tx = Tx(rows=[None])
    box, _ = admin_box(tx)
    assert refusal_of(lambda: box.admin_delete_role(ADMIN, 5, None)) == (404, "ROLE_NOT_FOUND", "The role does not exist.")
    assert (tx.commits, tx.rollbacks, tx.closed) == (0, 0, True)


def test_a_failed_audit_insert_rolls_back_the_role_and_the_error_is_not_swallowed():
    tx = Tx(rows=[{"role_id": 7}], fail={"INSERT INTO audit_log": RuntimeError("audit test failure")})
    box, _ = admin_box(tx)
    with pytest.raises(RuntimeError, match="audit test failure"):
        box.admin_create_role(ADMIN, "New role", None, "10.0.0.1")
    assert (tx.commits, tx.rollbacks, tx.closed) == (0, 1, True)


def test_a_unique_violation_is_the_same_409_and_other_errors_propagate():
    class Unique(Exception):
        sqlstate = "23505"
    tx = Tx(fail={"INSERT INTO roles": Unique("duplicate key value violates unique constraint secret_name")})
    box, _ = admin_box(tx)
    status, code, message = refusal_of(lambda: box.admin_create_role(ADMIN, "Dup", None, None))
    assert (status, code) == (409, "ADMIN_CONFLICT") and "secret_name" not in message and tx.rollbacks == 1
    boom = Tx(fail={"INSERT INTO roles": KeyError("x")})
    with pytest.raises(KeyError):
        admin_box(boom)[0].admin_create_role(ADMIN, "Dup", None, None)


def test_the_new_box_builds_its_two_limiters_from_the_config_box():
    box = api.identity_box(False, FakeDb())
    assert box.login_retry_after("10.0.0.1") is None and box.account_link_retry_after(None) is None
    one = api.InMemoryTokenBucket(api_settings(60, 1))
    limited = api.identity_box(False, FakeDb(), login_limiter=one)
    assert limited.login_retry_after("a") is None and limited.login_retry_after("a") >= 1 and limited.login_retry_after("b") is None


def api_settings(per_minute, burst):
    from app.boxes.config.api import RateLimitSettings
    return RateLimitSettings(per_minute, burst)


def _edge(box, permissions=("*",)):
    from app.api import admin_api, auth_api
    app = FastAPI()

    @app.middleware("http")
    async def actor(request: Request, call_next):
        request.state.principal = ADMIN
        request.state.authorization = rbac.Authorization(9, "admin@example.test", frozenset(permissions), (rbac.Scope(None, None),))
        return await call_next(request)

    app.include_router(admin_api.create_router(box))
    app.include_router(auth_api.create_router(box))
    return TestClient(app)


def test_the_edge_maps_a_refusal_to_the_same_json_and_retry_after_only_when_set():
    box = FakeIdentity(refusals={"login": api.IdentityRefusal(429, "AUTH_ACCOUNT_LOCKED", "Too many failed attempts.", 900),
                                 "admin_get_user": api.IdentityRefusal(404, "USER_NOT_FOUND", "The user does not exist.")})
    c = _edge(box)
    r = c.post("/auth/login", json={"email": "a@b.c", "password": "x"})
    assert (r.status_code, r.json(), r.headers["retry-after"]) == (
        429, {"detail": {"code": "AUTH_ACCOUNT_LOCKED", "message": "Too many failed attempts."}}, "900")
    r = c.get("/admin/users/3")
    assert (r.status_code, r.json()) == (404, {"detail": {"code": "USER_NOT_FOUND", "message": "The user does not exist."}})
    assert "retry-after" not in r.headers


def test_the_edge_checks_the_permission_before_calling_the_box_and_passes_plain_values():
    box = FakeIdentity()
    denied = _edge(box, permissions=("alerts.view",)).get("/admin/roles")
    assert (denied.status_code, denied.json()["detail"]["code"]) == (403, "AUTH_FORBIDDEN") and box.calls == []
    c = _edge(box)
    assert c.patch("/admin/roles/4", json={"scopes": [{"building_code": "B1"}], "name": "n"}).status_code == 200
    name, args = box.calls[-1]
    assert name == "admin_update_role" and args["role_id"] == 4
    assert args["scopes"] == [{"building_code": "B1", "system_type_code": None}] and set(args["changes"]) == {"scopes", "name"}
    assert c.post("/admin/users/3/disable").status_code == 200 and box.calls[-1][1]["changes"] == {"status": "disabled"}
    assert c.request("DELETE", "/admin/users/3", json={"confirm_email": "x@y.z"}).status_code == 200
    assert box.calls[-1][1] == {"user_id": 3, "confirm_email": "x@y.z"}


# ---- GET /admin/audit exclude_action (3.1.0): the real box builds the SQL, the fake and the edge pass the values through ----
class AuditTx(Tx):
    """Records (SQL, params); answers the count with ``total`` and the page query with ``items``."""

    def __init__(self, total=0, items=()):
        super().__init__()
        self.total, self.items, self.params, self._last = total, list(items), [], ""

    def execute(self, query, params=None):
        super().execute(query, params)
        self.params.append(params)
        self._last = query

    def fetchone(self):
        return {"n": self.total}

    def fetchall(self):
        return self.items


def audit_page(*, action=None, exclude=None, limit=50, offset=0, total=0, **filters):
    tx = AuditTx(total, [{"audit_id": 1}])
    box, _ = admin_box(tx)
    args = {"actor_user_id": None, "target_type": None, "target_id": None, "occurred_after": None, "occurred_before": None, **filters}
    page = box.admin_list_audit(action, args["actor_user_id"], args["target_type"], args["target_id"], args["occurred_after"],
                                args["occurred_before"], limit, offset, *([] if exclude is None else [exclude]))
    return page, tx


def test_audit_without_exclude_is_the_same_query_as_before():
    page, tx = audit_page(total=3)
    count_sql, page_sql = tx.sql
    assert "<> ALL" not in count_sql and "<> ALL" not in page_sql
    assert tx.params == [(), (50, 0)] and page["total"] == 3
    page, tx = audit_page(exclude=[], total=3)   # an empty list is the same as absent
    assert "<> ALL" not in tx.sql[0] and tx.params == [(), (50, 0)]


def test_audit_exclude_binds_one_array_in_the_count_and_the_page_query():
    page, tx = audit_page(exclude=["api.access_granted", "api.access_denied"], total=7, limit=5, offset=0)
    count_sql, page_sql = tx.sql
    assert "WHERE TRUE AND action <> ALL(%s)" in count_sql and "WHERE TRUE AND action <> ALL(%s)" in page_sql
    assert tx.params == [(["api.access_granted", "api.access_denied"],), (["api.access_granted", "api.access_denied"], 5, 0)]
    assert "api.access" not in count_sql + page_sql   # bound, never interpolated
    assert (page["total"], page["next_offset"]) == (7, 5)   # paging follows the filtered total


def test_audit_exclude_combines_with_the_other_filters_and_paging_ends_at_the_filtered_total():
    after = datetime(2026, 1, 1, tzinfo=timezone.utc)
    page, tx = audit_page(action="role.updated", exclude=["x"], actor_user_id=3, target_type="role", target_id="4",
                          occurred_after=after, total=2, limit=2, offset=0)
    assert "action=%s AND actor_user_id=%s AND target_type=%s AND target_id=%s AND action <> ALL(%s) AND occurred_at >= %s" in tx.sql[0]
    assert tx.params[0] == ("role.updated", 3, "role", "4", ["x"], after) and page["next_offset"] is None


def test_audit_same_value_in_action_and_exclude_is_an_empty_page_not_an_error():
    page, tx = audit_page(action="api.access_granted", exclude=["api.access_granted"], total=0)
    assert tx.params[0] == ("api.access_granted", ["api.access_granted"])   # the database answers: no row can match
    assert (page["total"], page["next_offset"]) == (0, None)


def test_the_edge_passes_exclude_action_values_and_absent_means_none():
    box = FakeIdentity()
    c = _edge(box)
    assert c.get("/admin/audit").status_code == 200 and box.calls[-1][1]["exclude_actions"] is None
    assert c.get("/admin/audit", params=[("exclude_action", "api.access_granted"), ("exclude_action", "x.y"),
                                          ("action", "role.created")]).status_code == 200
    assert box.calls[-1][1] == {"action": "role.created", "limit": 50, "offset": 0, "exclude_actions": ["api.access_granted", "x.y"]}


def test_the_edge_validates_exclude_action_size_and_the_openapi_documents_it():
    box = FakeIdentity()
    c = _edge(box)
    assert c.get("/admin/audit", params=[("exclude_action", f"a{i}") for i in range(10)]).status_code == 200
    n = len(box.calls)
    for bad in ([("exclude_action", f"a{i}") for i in range(11)], [("exclude_action", "")], [("exclude_action", "x" * 101)]):
        assert c.get("/admin/audit", params=bad).status_code == 422
    assert len(box.calls) == n   # refused before the box is called
    assert c.get("/admin/audit", params={"exclude_action": "x" * 100}).status_code == 200
    param = next(p for p in c.app.openapi()["paths"]["/admin/audit"]["get"]["parameters"] if p["name"] == "exclude_action")
    assert param["in"] == "query" and param["required"] is False
    assert param["schema"]["anyOf"][0]["type"] == "array" and param["schema"]["anyOf"][0]["maxItems"] == 10
    assert param["schema"]["anyOf"][0]["items"]["minLength"] == 1 and param["schema"]["anyOf"][0]["items"]["maxLength"] == 100


# ---- migration 024 guards the Administrator all-scope in the database; the API still refuses ANY scope edit on a system role ----
def _system_role(name):
    return {"role_id": 1, "name": name, "description": "d", "is_system": True, "created_at": None, "personal_user_id": None}


@pytest.mark.parametrize("name", ["Administrator", "Operation"])
def test_scope_changes_on_every_system_role_are_refused_as_before(name):
    tx = Tx(rows=[_system_role(name)])
    box, _ = admin_box(tx)
    authz = rbac.Authorization(9, "m@example.test", frozenset({"roles.manage"}), (rbac.Scope(None, None),))
    all_scope = [{"building_code": None, "system_type_code": None}]
    assert refusal_of(lambda: box.admin_update_role(ADMIN, authz, 1, {"scopes": all_scope}, all_scope, None)) == (
        409, "SYSTEM_ROLE_PROTECTED", "Only permissions can be changed on a system role.")
    assert (tx.commits, tx.rollbacks) == (0, 0) and not any("role_scopes" in q for q in tx.sql)


# ---- GET /auth/me scope building_code (3.2.0): real loader (scripted cursor) and the edge over the fake ----
def test_scope_building_code_is_display_only_and_never_changes_scope_semantics():
    with_code, without = rbac.Scope(3, "HVAC", "B-A"), rbac.Scope(3, "HVAC")
    assert with_code == without and hash(with_code) == hash(without) and len({with_code, without}) == 1
    a = rbac.Authorization(1, "u@x", frozenset({"alerts.view"}), (with_code,))
    b = rbac.Authorization(1, "u@x", frozenset({"alerts.view"}), (without,))
    assert a == b
    for building, system in ((3, "HVAC"), (3, "CCTV"), (4, "HVAC"), (None, None)):
        assert a.allows_scope(building, system) == b.allows_scope(building, system)


def test_real_loader_joins_the_building_code_and_all_buildings_has_none():
    class Cur:
        def __init__(self): self.sql = ""
        def execute(self, sql, *_): self.sql = sql
        def fetchall(self):
            base = {"email": "u@x", "role_name": "Operator", "permission_code": "alerts.view"}
            return [{**base, "scope_id": 1, "building_id": 3, "system_type_code": "HVAC", "building_code": "B-A"},
                    {**base, "scope_id": 2, "building_id": None, "system_type_code": "CCTV", "building_code": None}]
    cur = Cur()
    authz = rbac.load_authorization(cur, 5)
    assert "LEFT JOIN buildings b ON b.building_id = rs.building_id" in cur.sql
    assert [(s.building_id, s.building_code, s.system_type_code) for s in authz.scopes] == [
        (None, None, "CCTV"), (3, "B-A", "HVAC")]
    narrowed = authz.for_permissions(["alerts.view"])
    assert {(s.building_id, s.building_code) for s in narrowed.scopes} == {(3, "B-A"), (None, None)}


def test_auth_me_returns_building_code_per_scope_through_the_fake():
    from fastapi import FastAPI, Request
    from app.api import auth_api
    from app.boxes.identity.impl import auth_service
    app = FastAPI()
    principal = auth_service.Principal("user", 14, "u@example.test", "U")
    authz = rbac.Authorization(14, "u@example.test", frozenset({"alerts.view"}),
                               (rbac.Scope(None, "CCTV"), rbac.Scope(3, "HVAC", "B-A")))

    @app.middleware("http")
    async def attach(request: Request, call_next):
        request.state.principal, request.state.authorization = principal, authz
        return await call_next(request)

    app.include_router(auth_api.create_router(FakeIdentity()))
    body = TestClient(app).get("/auth/me").json()
    assert body["effective"]["scopes"] == [
        {"building_id": None, "building_code": None, "system_type_code": "CCTV"},
        {"building_id": 3, "building_code": "B-A", "system_type_code": "HVAC"}]


# ---- POST /auth/change-password (3.3.0): the fake and the real box behind the same edge ----
CURRENT = api.Principal("user", 1, "u@example.test", "U", 5)
OLD_PW, NEW_PW = "old passphrase 12345", "new passphrase 67890"


def _change_client(box, principal=CURRENT):
    from app.api import auth_api
    app = FastAPI()

    @app.middleware("http")
    async def signed_in(request: Request, call_next):
        request.state.principal = principal
        return await call_next(request)

    app.include_router(auth_api.create_router(box))
    return TestClient(app)


def _change(client, current=OLD_PW, new=NEW_PW):
    return client.post("/auth/change-password", json={"current_password": current, "new_password": new})


def test_the_fake_change_password_records_the_call_and_the_edge_answers_changed():
    fake = FakeIdentity()
    r = _change(_change_client(fake))
    assert (r.status_code, r.json()) == (200, {"status": "changed"})
    (name, args), = [c for c in fake.calls if c[0] == "change_password"]
    assert args["principal"] is CURRENT and "password" not in json.dumps({k: v for k, v in args.items() if k != "principal"})


@pytest.mark.parametrize("refusal,status,code", [
    (api.IdentityRefusal(403, "AUTH_CURRENT_PASSWORD_INCORRECT", "Current password is incorrect."), 403, "AUTH_CURRENT_PASSWORD_INCORRECT"),
    (api.IdentityRefusal(429, "AUTH_ACCOUNT_LOCKED", "Too many failed attempts.", 900), 429, "AUTH_ACCOUNT_LOCKED"),
    (api.IdentityRefusal(422, "AUTH_PASSWORD_POLICY", "Password must be at least 12 characters."), 422, "AUTH_PASSWORD_POLICY"),
    (api.IdentityRefusal(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly."), 503, "AUTH_UNAVAILABLE"),
])
def test_the_edge_maps_every_change_password_refusal_and_never_answers_401(refusal, status, code):
    r = _change(_change_client(FakeIdentity(refusals={"change_password": refusal})))
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code) and r.status_code != 401
    assert ("retry-after" in r.headers) == (refusal.retry_after is not None)
    assert OLD_PW not in r.text and NEW_PW not in r.text


def test_the_edge_refuses_without_a_user_principal_before_calling_the_box():
    fake = FakeIdentity()
    for who in (None, SERVICE):
        r = _change(_change_client(fake, who))
        assert (r.status_code, r.json()["detail"]["code"]) == (403, "AUTH_FORBIDDEN")
    assert not [c for c in fake.calls if c[0] == "change_password"]


def test_the_real_change_password_commits_a_refusal_and_closes_the_connection():
    tx = Tx(rows=[{"user_id": 1, "email": "u@example.test", "password_hash": "scrypt$bad", "auth_provider": "local",
                   "failed_login_count": 0, "locked_until": None}])
    box, opened = admin_box(tx)
    status, code, message = refusal_of(lambda: box.change_password(CURRENT, current_password=OLD_PW, new_password=NEW_PW, source_ip="10.0.0.1"))
    assert (status, code, message) == (403, "AUTH_CURRENT_PASSWORD_INCORRECT", "Current password is incorrect.")
    assert (tx.commits, tx.closed, len(opened)) == (1, True, 1)   # the failure counter and the audit row persist
    assert any("failed_login_count" in q for q in tx.sql) and not any("password_hash = %s" in q for q in tx.sql)


def test_the_real_change_password_is_a_503_without_driver_text_when_the_database_is_down():
    box, _ = admin_box(down=True)
    assert refusal_of(lambda: box.change_password(CURRENT, current_password=OLD_PW, new_password=NEW_PW, source_ip=None)) == (
        503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
