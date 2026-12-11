"""Contract of the Identity box (api.py): the real implementation over a scripted fake connection (no database, no network) and
the fake in tests/fakes/identity.py. Pins what the shell and the other boxes rely on: the Protocol shape, plain-data health,
the per-request scope decision with its audit row (granted, denied, hidden, unavailable, no driver text), the Socket.IO checks,
the scope lookups moved from the DB box, the HTTP middleware that maps decisions to 401/403/404/503, and that the box reaches
the database only through the DB box api. Ahmed's modules (auth_service, rbac, tokens, passwords, mail) keep their own tests."""
import ast
import asyncio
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
    assert api.CONTRACT_VERSION == "2.1.0"   # 2.0.0 (step 12): R3-3 names removed (MAJOR); 2.1.0 (step 22c): building_id added (MINOR)
    names = ("resolve_principal", "token_from_authorization", "service_route_allowed", "validate_security", "require_service_token",
             "authorize_request", "alert_delivery_decision", "authenticate_socket", "load_socket_authorization",
             "building_codes", "building_id", "restrict_filter_options", "health")
    shape = {n: list(inspect.signature(getattr(api.IdentityAPI, n)).parameters) for n in names}
    assert shape["authorize_request"] == ["self", "principal", "method", "path", "query_params", "client_ip", "read_json"]
    assert shape["alert_delivery_decision"] == ["self", "principal", "building_id", "system_code"]
    assert shape["authenticate_socket"] == ["self", "auth", "cookie_header"] and shape["building_codes"] == ["self", "building_ids"]
    assert shape["building_id"] == ["self", "building_code"]
    assert issubclass(api.AuthBackendUnavailable, api.IdentityError) and issubclass(api.AuthBackendUnavailable, RuntimeError)
    assert api.AuthBackendUnavailable.retryable and api.AuthorizationUnavailable.code == "AUTHZ_UNAVAILABLE"


@pytest.mark.parametrize("box", [real(), FakeIdentity()])
def test_health_is_plain_data_and_never_raises(box):
    h = box.health()
    assert isinstance(h, dict) and (h["box"], h["status"], h["contract_version"]) == ("identity", "ok", "2.1.0")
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
