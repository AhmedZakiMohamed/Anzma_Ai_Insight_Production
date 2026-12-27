"""Guided BMS connections (Core side): profiles, validation, permissions, secret handling, retry guard, status handling, runtime call.

Backend unit tests. The store is an in-memory stand-in for the DB box functions (no database; the SQL and the real pgcrypto encryption are proved by
tests/integration/test_bms_connections_sql.py); the routes run behind the REAL Identity middleware and RBAC policy table over scripted users;
the connector runtime is replaced by a scripted function or, for the HTTP call itself, a loopback fake server. NO building system, NO EBO
and NO live connector is contacted: real-BMS behaviour is UNVERIFIED by this file.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.api import bms_connections_api as api  # noqa: E402
from app.api.auth_middleware import create_middleware  # noqa: E402
from app.boxes.db import api as db_api  # noqa: E402
from app.boxes.identity import api as identity_api  # noqa: E402
from app.boxes.identity.impl import rbac  # noqa: E402
from app.boxes.ingestion.api import IngestionError, ingestion_box  # noqa: E402
from app.boxes.ingestion.impl import connections as conns  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

PASSWORD = "Sup3r-Secret-Pw!"
KEY = "k" * 40
EBO = {"host": "ebo.site.test", "port": 443, "username": "svc-anzma", "password": PASSWORD, "ca_file": "site-root-ca.pem"}
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ in-memory store
class Store:
    def __init__(self):
        self.rows, self.tests, self.audit, self.secrets, self.n = {}, [], [], {}, 0
        self.clock = NOW

    def public(self, r):
        return {k: v for k, v in r.items() if k != "_secret"}


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Conn:
    def cursor(self): return Cur()
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


class Db:
    def connection(self, **_): return Conn()


class Limiter:
    def retry_after(self, key): return None


BUILDINGS = {"MAIN": 5, "ANNEX": 6}


def install(monkeypatch, store: Store):
    monkeypatch.setenv("ANZMA_CONNECTOR_ENCRYPTION_KEY", KEY)
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_TOKEN", "t" * 40)
    m = lambda name, fn: monkeypatch.setattr(db_api, name, fn)   # noqa: E731
    m("connections_schema_ready", lambda cur: True)
    ids = {v: k for k, v in BUILDINGS.items()}

    def view(r):
        out = {k: v for k, v in r.items() if k != "_secret"}
        out["has_secret"] = r["_secret"] is not None
        out["building_code"] = ids.get(r["building_id"])
        return out
    m("list_connection_rows", lambda cur, bids: [view(r) for r in sorted(store.rows.values(), key=lambda r: r["name"].lower())
                                                 if bids is None or r["building_id"] in bids])
    m("get_connection_row", lambda cur, cid, lock=False: view(store.rows[cid]) if cid in store.rows else None)

    def secret(cur, cid, key):
        if key != KEY:
            raise ValueError("wrong key")
        return store.rows[cid]["_secret"]
    m("connection_secret", secret)
    m("name_taken", lambda cur, name, except_id=None: any(r["name"].lower() == name.lower() and r["connection_id"] != except_id for r in store.rows.values()))

    def insert(cur, *, name, profile_id, adapter_id, vendor, product_model, building_id, settings, secret_json, key, key_id, user_id):
        assert key == (KEY if secret_json else "")
        store.n += 1
        cid = f"00000000-0000-4000-8000-{store.n:012d}"
        store.rows[cid] = {"connection_id": cid, "name": name.strip(), "profile_id": profile_id, "adapter_id": adapter_id, "vendor": vendor,
                           "product_model": product_model, "building_id": building_id, "settings": settings, "_secret": secret_json,
                           "config_version": 1, "credentials_version": 1, "status": "untested", "last_tested_at": None, "last_success_at": None,
                           "last_test_credentials_version": None, "created_at": store.clock, "updated_at": store.clock}
        return cid
    m("insert_connection", insert)

    def update(cur, cid, *, name, vendor, product_model, building_id, settings, replace_secret_json, key, key_id, credentials_changed, user_id):
        r = store.rows[cid]
        changed = settings != r["settings"] or credentials_changed
        r.update(name=name.strip(), vendor=vendor, product_model=product_model, building_id=building_id, settings=settings,
                 config_version=r["config_version"] + 1, credentials_version=r["credentials_version"] + (1 if credentials_changed else 0))
        if replace_secret_json is not None:
            r["_secret"] = replace_secret_json
        if changed:
            r["status"] = "untested"
    m("update_connection", update)
    m("delete_connection", lambda cur, cid: store.rows.pop(cid, None) is not None)
    m("claim_connection_test", lambda cur, cid: store.rows[cid].update(last_tested_at=store.clock))

    def insert_test(cur, cid, **kw):
        store.tests.append({"test_id": len(store.tests) + 1, "connection_id": cid, "tested_at": store.clock, **kw})
        return len(store.tests)
    m("insert_test_result", insert_test)

    def record(cur, cid, *, status, credentials_version):
        r = store.rows[cid]
        r.update(status=status, last_tested_at=store.clock, last_test_credentials_version=credentials_version)
        if status in ("connected", "connected_with_warnings"):
            r["last_success_at"] = store.clock
    m("record_connection_status", record)

    def tests(cur, cid, limit=20):
        return [t for t in reversed(store.tests) if t["connection_id"] == cid][:limit]
    m("recent_test_rows", tests)
    m("last_test_row", lambda cur, cid: (tests(cur, cid, 1) or [None])[0])
    m("insert_connection_audit", lambda cur, **kw: store.audit.append(kw))


def box():
    return ingestion_box(Db(), Limiter())


# ------------------------------------------------------------------------------------------------ users, app and runtime stand-in
def principal(n):
    return identity_api.Principal("user", n, f"u{n}@example.test", "U", 5)


def authz(user_id, permissions, *scopes):
    return rbac.Authorization(user_id, f"u{user_id}@example.test", frozenset(permissions), tuple(scopes), (),
                              {p: tuple(scopes) for p in permissions})


class RbacIdentity(FakeIdentity):
    def __init__(self, users):
        super().__init__(principals={f"t{n}": principal(n) for n in users}, ids=BUILDINGS)
        self.users = users

    async def authorize_request(self, principal, *, method, path, query_params, client_ip, read_json):
        a = self.users[principal.user_id]
        denied = rbac.permission_denial(a, method, path)
        if denied is None:
            a = a.for_permissions([rbac.route_permission(method, path)])
        return identity_api.AccessDecision(denied, False, a, None)


ALL = rbac.Scope(None, None)
USERS = {
    1: authz(1, {"*"}, ALL),                                                           # administrator
    2: authz(2, {"sources.view", "connectors.test"}, ALL),                             # technical: view + test, cannot change
    3: authz(3, {"sources.view", "connectors.test", "sources.manage"}, rbac.Scope(5, None)),   # manager limited to building MAIN
    4: authz(4, {"dashboard.view"}, ALL),                                              # no connection permission at all
    5: authz(5, {"sources.view"}, ALL),                                                # view only
    6: authz(6, {"sources.view", "connectors.test", "sources.manage"}, rbac.Scope(5, "HVAC")),   # system-limited scope
}


class Runtime:
    """Scripted connector runtime: returns the next scripted result and records what Core sent."""
    def __init__(self):
        self.results, self.sent = [], []

    async def __call__(self, settings, prepared):
        self.sent.append({"adapter_id": prepared["adapter_id"], "settings": dict(prepared["settings"]), "secrets": dict(prepared["secrets"])})
        item = self.results.pop(0) if self.results else ok_result()
        if isinstance(item, Exception):
            raise item
        return item


def stage(id, status="passed", **kw):
    return {"id": id, "status": status, "message": f"{id} {status}", "category": kw.get("category"), "code": kw.get("code"), "hint": kw.get("hint"),
            "details": kw.get("details", {}), "started_at": "2026-12-21T09:00:00Z", "duration_ms": 3}


def ok_result(warnings=()):
    ids = ("configuration", "destination", "dns", "tcp", "tls", "authentication", "protocol", "read_service")
    return {"ok": True, "category": None, "code": None, "failed_stage": None, "warnings": list(warnings), "duration_ms": 80,
            "stages": [stage(i, "warning" if i in warnings else "passed") for i in ids], "not_tested": ["read_authorization"]}


def failed_result(failed, category, code):
    ids = ("configuration", "destination", "dns", "tcp", "tls", "authentication", "protocol", "read_service")
    stages = []
    for i in ids:
        stages.append(stage(i, "failed", category=category, code=code, hint="Do this.") if i == failed
                      else stage(i, "passed" if ids.index(i) < ids.index(failed) else "not_run"))
    return {"ok": False, "category": category, "code": code, "failed_stage": failed, "warnings": [], "duration_ms": 40, "stages": stages,
            "not_tested": ["read_authorization"]}


@pytest.fixture
def world(monkeypatch, _clock):
    store, runtime = Store(), Runtime()
    _clock["store"] = store
    install(monkeypatch, store)
    monkeypatch.setattr(api, "_ask_runtime", runtime)
    app = FastAPI()
    app.middleware("http")(create_middleware(RbacIdentity(USERS)))
    app.include_router(api.create_router(RbacIdentity(USERS), box()))
    client = TestClient(app)

    class W:
        pass
    w = W()
    w.store, w.runtime, w.client = store, runtime, client
    w.call = lambda method, path, user, body=None: client.request(method, "/api/v1/bms-connections" + path, json=body,
                                                                   headers={"Authorization": f"Bearer t{user}"} if user else {})
    w.create = lambda user=1, **over: w.call("POST", "", user, {"name": "Lab EBO", "profile_id": "ebo-ews", "building_code": "MAIN",
                                                                "values": {**EBO}, **over})
    return w


def advance(world, seconds):
    world.store.clock = world.store.clock + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    """The retry guard compares with the wall clock: make ``datetime.now`` follow the store's clock."""
    holder = {}

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return holder["store"].clock if "store" in holder else NOW
    monkeypatch.setattr(conns, "datetime", FakeDatetime)
    yield holder


# ------------------------------------------------------------------------------------------------ profiles: what is actually implemented
def test_profiles_list_exactly_the_implemented_connectors_and_state_vendor_versus_protocol(world):
    body = world.call("GET", "/profiles", 5).json()
    ids = {p["profile_id"]: p for p in body["items"]}
    assert set(ids) == {"ebo-ews", "bacnet-ip", "mqtt"}
    assert ids["ebo-ews"]["vendor_support"] == "vendor-specific" and ids["ebo-ews"]["vendor"] == "Schneider Electric"
    for protocol_only in ("bacnet-ip", "mqtt"):
        assert ids[protocol_only]["vendor_support"] == "protocol-only" and ids[protocol_only]["vendor"] is None
        assert "does not imply" in ids[protocol_only]["summary"] or "vendor-neutral" in ids[protocol_only]["summary"].lower()
    assert [f["name"] for f in ids["bacnet-ip"]["fields"] if f["secret"]] == []                  # BACnet has no credentials
    assert [f["name"] for f in ids["ebo-ews"]["fields"] if f["secret"]] == ["password"]
    assert body["runtime_configured"] is True and body["secret_storage_configured"] is True
    blob = json.dumps(body).lower()
    assert "siemens" not in blob and "honeywell" not in blob and "johnson" not in blob           # no vendor claimed by protocol availability
    assert "verify_tls" not in blob                                                               # certificate verification cannot be switched off here


def test_every_profile_output_is_accepted_by_the_real_adapter_descriptor():
    """Core's field catalogue and the runtime adapters must agree: what validate_values produces passes the adapter's own configuration check."""
    from connectors.runtime.config import InstanceConfig, validate_instance_config
    from connectors.runtime.builtin import default_registry
    registry = default_registry()
    samples = {"ebo-ews": EBO, "mqtt": {"host": "broker.site.test", "port": 8883, "tls": True, "username": "u", "password": "pw-123456", "ca_file": "ca.pem"},
               "bacnet-ip": {"device_addresses": "10.1.1.1, 10.1.1.2:47809", "timeout_seconds": 2, "retries": 0}}
    for profile in conns.profiles():
        settings, secrets = conns.validate_values(profile["profile_id"], samples[profile["profile_id"]], creating=True)
        registration = registry.get(profile["adapter_id"])
        settings = {**settings, **({"ca_file": "/ca/" + settings["ca_file"]} if "ca_file" in settings else {})}
        validate_instance_config(InstanceConfig("x", profile["adapter_id"], settings, {k: "ref" for k in (secrets or {})}), registration)
        assert set(conns.form_values(profile["profile_id"], conns.validate_values(profile["profile_id"], samples[profile["profile_id"]], creating=True)[0])) <= \
            {f["name"] for f in profile["fields"]}


# ------------------------------------------------------------------------------------------------ validation (shape only; the runtime re-validates)
def invalid(profile, values, creating=True, **kw):
    with pytest.raises(IngestionError) as err:
        conns.validate_values(profile, values, creating=creating, **kw)
    assert err.value.code in ("CONNECTION_INVALID", "PROFILE_UNKNOWN")
    return getattr(err.value, "field_errors", {})


@pytest.mark.parametrize("override,field", [
    ({"host": ""}, "host"), ({"host": "https://ebo.site.test"}, "host"), ({"host": "ebo.site.test/path"}, "host"), ({"host": "ebo .test"}, "host"),
    ({"host": "127.0.0.1"}, "host"), ({"host": "169.254.169.254"}, "host"), ({"host": "0.0.0.0"}, "host"), ({"host": "224.0.0.1"}, "host"),
    ({"port": 0}, "port"), ({"port": 70000}, "port"), ({"port": "abc"}, "port"), ({"port": True}, "port"), ({"port": float("nan")}, "port"),
    ({"username": ""}, "username"), ({"password": ""}, "password"), ({"password": "a\nb"}, "password"), ({"password": "x" * 5000}, "password"),
    ({"ca_file": "../ca.pem"}, "ca_file"), ({"ca_file": "/etc/ca.pem"}, "ca_file"), ({"ca_file": "dir/ca.pem"}, "ca_file"),
    ({"timeout": 0}, "timeout"), ({"timeout": 999}, "timeout"), ({"verify_tls": False}, "verify_tls"), ({"surprise": 1}, "surprise"),
])
def test_ebo_validation_names_the_field_and_never_echoes_the_value(override, field):
    values = {**EBO, **override}
    fields = invalid("ebo-ews", values)
    assert field in fields
    assert all(PASSWORD not in m and (str(override[field]) not in m or str(override[field]) in ("", "0", "1")) for m in fields.values())


def test_a_valid_ebo_form_builds_the_adapter_settings():
    settings, secrets = conns.validate_values("ebo-ews", EBO, creating=True)
    assert settings == {"base_url": "https://ebo.site.test", "user": "svc-anzma", "ca_file": "site-root-ca.pem"} and secrets == {"password": PASSWORD}
    custom, _ = conns.validate_values("ebo-ews", {**EBO, "port": 8443, "timeout": 12, "ca_file": ""}, creating=True)
    assert custom == {"base_url": "https://ebo.site.test:8443", "user": "svc-anzma", "timeout": 12}
    assert conns.form_values("ebo-ews", custom) == {"host": "ebo.site.test", "port": 8443, "username": "svc-anzma", "ca_file": "", "timeout": 12}


def test_editing_may_leave_the_password_blank_but_creating_may_not():
    values = {k: v for k, v in EBO.items() if k != "password"}
    assert conns.validate_values("ebo-ews", values, creating=False, has_secret=True)[1] is None
    assert "password" in invalid("ebo-ews", values, creating=False, has_secret=False)
    assert "password" in invalid("ebo-ews", values, creating=True)


def test_mqtt_cleartext_needs_an_explicit_acknowledgement_and_tls_forbids_it():
    base = {"host": "broker.site.test", "port": 1883, "username": "u", "password": "pw-123456"}
    assert "allow_cleartext" in invalid("mqtt", {**base, "tls": False})
    assert conns.validate_values("mqtt", {**base, "tls": False, "allow_cleartext": True}, creating=True)[0] == {
        "broker": "broker.site.test:1883", "username": "u", "tls": False, "allow_cleartext": True}
    assert "allow_cleartext" in invalid("mqtt", {**base, "port": 8883, "tls": True, "allow_cleartext": True})
    assert "ca_file" in invalid("mqtt", {**base, "tls": False, "allow_cleartext": True, "ca_file": "ca.pem"})
    assert conns.validate_values("mqtt", {**base, "port": 8883}, creating=True)[0] == {"broker": "broker.site.test:8883", "username": "u", "tls": True}


@pytest.mark.parametrize("addresses,ok", [("10.1.1.1", True), ("10.1.1.1, 10.1.1.2:47809", True), ("", False), ("10.1.1.1, 10.1.1.1", False),
                                          ("10.1.1.1:99999", False), ("10.1.1.1:abc", False), ("127.0.0.1", False), ("224.0.0.1", False),
                                          (",".join(f"10.0.{i // 250}.{i % 250 + 1}" for i in range(65)), False)])
def test_bacnet_device_addresses(addresses, ok):
    if ok:
        settings, secrets = conns.validate_values("bacnet-ip", {"device_addresses": addresses}, creating=True)
        assert secrets is None and "device_addresses" in settings
    else:
        assert "device_addresses" in invalid("bacnet-ip", {"device_addresses": addresses})


def test_an_unknown_profile_and_a_field_of_another_profile_are_refused():
    invalid("siemens-desigo", {})
    assert "device_addresses" in invalid("ebo-ews", {**EBO, "device_addresses": "10.1.1.1"})


# ------------------------------------------------------------------------------------------------ permissions
def test_permission_matrix_over_the_real_rbac_table(world):
    cid = world.create().json()["connection_id"]
    reads = [("GET", ""), ("GET", "/profiles"), ("GET", f"/{cid}")]
    writes = [("POST", ""), ("PUT", f"/{cid}"), ("DELETE", f"/{cid}")]
    body = {"name": "x", "profile_id": "ebo-ews", "building_code": "MAIN", "values": EBO}
    for method, path in reads:
        assert world.call(method, path, None).status_code == 401
        assert world.call(method, path, 4).status_code == 403                    # no permission
        assert world.call(method, path, 5).status_code == 200                    # sources.view
    for method, path in writes:
        assert world.call(method, path, 5, body).status_code == 403              # view-only cannot change
        assert world.call(method, path, 2, body).status_code == 403              # technician (test only) cannot change
    assert world.call("POST", f"/{cid}/test", 5).status_code == 403              # view-only cannot test
    assert world.call("POST", f"/{cid}/test", 4).status_code == 403
    assert world.call("POST", f"/{cid}/test", 2).status_code == 200              # connectors.test can test
    assert world.call("POST", f"/{cid}/test", None).status_code == 401
    assert rbac.route_permission("POST", f"/api/v1/bms-connections/{cid}/test") == "connectors.test"
    assert rbac.route_permission("PUT", f"/api/v1/bms-connections/{cid}") == "sources.manage"
    assert rbac.route_permission("GET", "/api/v1/bms-connections") == "sources.view"


def test_building_scope_limits_what_can_be_seen_changed_and_tested(world):
    main = world.create(1, name="Main", building_code="MAIN").json()["connection_id"]
    annex = world.create(1, name="Annex", building_code="ANNEX").json()["connection_id"]
    shared = world.create(1, name="Unassigned", building_code=None).json()["connection_id"]
    assert [c["name"] for c in world.call("GET", "", 3).json()["items"]] == ["Main"]
    for cid in (annex, shared):                                                  # out of scope looks exactly like unknown
        for method, path in (("GET", f"/{cid}"), ("DELETE", f"/{cid}"), ("POST", f"/{cid}/test")):
            got = world.call(method, path, 3)
            assert got.status_code == 404 and got.json()["detail"]["code"] == "CONNECTION_NOT_FOUND"
    assert world.call("POST", "", 3, {"name": "n", "profile_id": "ebo-ews", "building_code": "ANNEX", "values": EBO}).status_code == 403
    assert world.call("POST", "", 3, {"name": "n", "profile_id": "ebo-ews", "values": EBO}).status_code == 403     # no building needs the all-buildings scope
    assert world.call("POST", "", 3, {"name": "n", "profile_id": "ebo-ews", "building_code": "MAIN", "values": EBO}).status_code == 201
    assert world.call("GET", f"/{main}", 3).status_code == 200
    assert world.call("GET", "", 6).status_code == 403                           # a system-restricted scope cannot manage a whole-building connection
    assert world.call("POST", "", 1, {"name": "n2", "profile_id": "ebo-ews", "building_code": "NOPE", "values": EBO}).json()["detail"]["code"] == "BUILDING_UNKNOWN"


# ------------------------------------------------------------------------------------------------ secrets
def test_no_response_ever_contains_the_password_and_it_is_not_logged_or_audited(world, caplog):
    with caplog.at_level(logging.DEBUG):
        created = world.create()
        cid = created.json()["connection_id"]
        responses = [created, world.call("GET", "", 1), world.call("GET", f"/{cid}", 1), world.call("POST", f"/{cid}/test", 1),
                     world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO 2", "building_code": "MAIN", "values": {**EBO, "password": "Another-Pw-99!"}}),
                     world.call("GET", f"/{cid}", 1)]
        world.runtime.results.append(failed_result("authentication", "authentication", "AUTH_REJECTED"))
        advance(world, 60)
        responses.append(world.call("POST", f"/{cid}/test", 1))
        invalid_body = world.call("POST", "", 1, {"name": "bad", "profile_id": "ebo-ews", "values": {**EBO, "host": "bad host", "password": PASSWORD}})
        responses.append(invalid_body)
    assert invalid_body.status_code == 422
    for r in responses:
        assert PASSWORD not in r.text and "Another-Pw-99!" not in r.text
    assert created.json()["secrets"] == {"password": True}                          # the only thing said about it: it exists
    assert PASSWORD not in caplog.text and "Another-Pw-99!" not in caplog.text
    assert PASSWORD not in json.dumps(world.store.audit, default=str) and "Another-Pw-99!" not in json.dumps(world.store.audit, default=str)
    assert PASSWORD not in json.dumps(world.store.tests, default=str)
    assert all("password" not in json.dumps(world.store.public(r)["settings"]).lower() for r in world.store.rows.values())    # settings hold no credential


def test_the_credential_reaches_the_runtime_in_memory_and_is_dropped(world):
    cid = world.create().json()["connection_id"]
    world.call("POST", f"/{cid}/test", 1)
    sent = world.runtime.sent[0]
    assert sent["secrets"] == {"password": PASSWORD} and sent["adapter_id"] == "anzma.ebo-ews"
    assert sent["settings"] == {"base_url": "https://ebo.site.test", "user": "svc-anzma", "ca_file": "site-root-ca.pem"}


def test_a_blank_password_on_edit_keeps_the_saved_one_and_a_new_one_replaces_it(world):
    cid = world.create().json()["connection_id"]
    keep = {k: v for k, v in EBO.items() if k != "password"}
    got = world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO", "building_code": "MAIN", "values": keep, "config_version": 1})
    assert got.status_code == 200 and world.store.rows[cid]["_secret"] == json.dumps({"password": PASSWORD})
    world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO", "building_code": "MAIN", "values": {**keep, "password": "New-Pw-123!"}})
    assert world.store.rows[cid]["_secret"] == json.dumps({"password": "New-Pw-123!"})


def test_credential_storage_must_be_configured_before_a_password_is_accepted(world, monkeypatch):
    monkeypatch.setenv("ANZMA_CONNECTOR_ENCRYPTION_KEY", "short")
    got = world.create()
    assert got.status_code == 503 and got.json()["detail"]["code"] == "SECRET_STORAGE_NOT_CONFIGURED" and not world.store.rows
    ok = world.call("POST", "", 1, {"name": "No credentials", "profile_id": "bacnet-ip", "building_code": "MAIN", "values": {"device_addresses": "10.1.1.1"}})
    assert ok.status_code == 201 and ok.json()["secrets"] == {}                     # a protocol without credentials needs no key


def test_a_secret_that_cannot_be_decrypted_is_a_typed_error_not_a_crash(world, monkeypatch):
    cid = world.create().json()["connection_id"]
    monkeypatch.setenv("ANZMA_CONNECTOR_ENCRYPTION_KEY", "z" * 40)
    got = world.call("POST", f"/{cid}/test", 1)
    assert got.status_code == 503 and got.json()["detail"]["code"] == "SECRET_UNREADABLE" and world.runtime.sent == []


def test_the_classifier_redacts_a_credential_that_leaks_into_a_runtime_stage():
    leaked = failed_result("protocol", "protocol", "PROTOCOL_FAILED")
    leaked["stages"][6]["message"] = f"server said: bad login {PASSWORD}"
    leaked["stages"][6]["details"] = {"echo": PASSWORD, "nested": {"x": [PASSWORD]}}
    out = conns.classify(leaked, "untested", {"password": PASSWORD})
    assert PASSWORD not in json.dumps(out) and "[redacted]" in json.dumps(out)


def test_stage_details_are_reduced_to_safe_scalars():
    result = ok_result()
    result["stages"][0]["details"] = {"host": "h", "obj": object(), "deep": {"a": {"b": {"c": 1}}}, "long": "x" * 900, "list": list(range(50))}
    details = conns.classify(result, "untested", {})["stages"][0]["details"]
    assert details["obj"] is None and details["deep"] == {"a": None} and len(details["long"]) == 200 and len(details["list"]) == 8


# ------------------------------------------------------------------------------------------------ CRUD behaviour
def test_create_list_get_update_delete_roundtrip_and_audit(world):
    created = world.create(vendor="Schneider Electric", product_model="EBO 6.0").json()
    cid = created["connection_id"]
    assert created["status"] == "untested" and created["can_test"] is True and created["building_code"] == "MAIN"
    assert created["values"] == {"host": "ebo.site.test", "port": 443, "username": "svc-anzma", "ca_file": "site-root-ca.pem", "timeout": 30}
    assert created["protocol"].startswith("EcoStruxure") and created["vendor"] == "Schneider Electric"
    assert [c["connection_id"] for c in world.call("GET", "", 1).json()["items"]] == [cid]
    updated = world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO", "building_code": "MAIN", "values": {**EBO, "host": "ebo2.site.test"}, "config_version": 1})
    assert updated.status_code == 200 and updated.json()["values"]["host"] == "ebo2.site.test" and updated.json()["config_version"] == 2
    assert world.call("DELETE", f"/{cid}", 1).json() == {"deleted": True} and world.call("GET", f"/{cid}", 1).status_code == 404
    assert [a["action"] for a in world.store.audit] == ["connection.created", "connection.updated", "connection.deleted"]
    assert all(a["actor_email"] == "u1@example.test" for a in world.store.audit)


def test_duplicate_names_and_stale_edits_are_refused(world):
    world.create(name="Lab EBO")
    dup = world.create(name="  lab ebo ")
    assert dup.status_code == 422 and "name" in dup.json()["detail"]["fields"]
    other = world.create(name="Other").json()["connection_id"]
    stale = world.call("PUT", f"/{other}", 1, {"name": "Other", "building_code": "MAIN", "values": EBO, "config_version": 99})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "CONNECTION_CHANGED"


def test_malformed_bodies_are_refused(world):
    assert world.call("POST", "", 1, None).status_code == 422
    assert world.client.post("/api/v1/bms-connections", content=b"x" * 20000, headers={"Authorization": "Bearer t1"}).status_code == 413
    assert world.call("GET", "/not-a-uuid", 1).status_code == 403     # a path the policy table does not name is denied before any handler runs


# ------------------------------------------------------------------------------------------------ status handling and the retry guard
def test_statuses_follow_the_test_outcome_and_unavailable_runtime_changes_nothing(world):
    cid = world.create().json()["connection_id"]
    world.runtime.results.append(ok_result())
    got = world.call("POST", f"/{cid}/test", 1).json()
    assert got["status"] == "connected" and got["last_success_at"] and got["last_test"]["ok"] is True and got["last_test"]["failed_stage"] is None
    assert [s["id"] for s in got["last_test"]["stages"]][:3] == ["configuration", "destination", "dns"]
    advance(world, 60)
    world.runtime.results.append(ok_result(warnings=("tls",)))
    assert world.call("POST", f"/{cid}/test", 1).json()["status"] == "connected_with_warnings"
    advance(world, 60)
    world.runtime.results.append(failed_result("tcp", "network", "TCP_TIMEOUT"))
    lost = world.call("POST", f"/{cid}/test", 1).json()
    assert lost["status"] == "connection_lost" and lost["last_success_at"] is not None          # it worked before and now does not
    advance(world, 60)
    world.runtime.results.append(HTTPExceptionFactory())
    down = world.call("POST", f"/{cid}/test", 1)
    assert down.status_code == 503 and down.json()["detail"]["code"] == "RUNTIME_UNAVAILABLE"
    assert world.call("GET", f"/{cid}", 1).json()["status"] == "connection_lost"                 # nothing was claimed about the building system
    assert world.store.audit[-1]["action"] == "connection.test_unavailable"


def HTTPExceptionFactory():
    from fastapi import HTTPException
    return HTTPException(503, detail={"code": "RUNTIME_UNAVAILABLE", "message": "m"})


@pytest.mark.parametrize("failed,category,code,status", [
    ("configuration", "configuration", "SETTINGS_INVALID", "configuration_invalid"),
    ("destination", "policy", "DESTINATION_NOT_ALLOWED", "configuration_invalid"),
    ("dns", "network", "DNS_FAILED", "connection_failed"), ("tcp", "network", "TCP_REFUSED", "connection_failed"),
    ("tls", "tls", "TLS_UNKNOWN_CA", "connection_failed"), ("authentication", "authentication", "AUTH_REJECTED", "authentication_failed"),
    ("protocol", "timeout", "PROTOCOL_TIMEOUT", "connection_failed"), ("read_service", "authorization", "NOT_AUTHORIZED", "connection_failed"),
])
def test_each_failure_kind_maps_to_its_own_state_and_keeps_its_category_and_hint(world, failed, category, code, status):
    cid = world.create().json()["connection_id"]
    world.runtime.results.append(failed_result(failed, category, code))
    got = world.call("POST", f"/{cid}/test", 1).json()
    assert got["status"] == status and got["last_test"]["category"] == category and got["last_test"]["code"] == code
    bad = next(s for s in got["last_test"]["stages"] if s["status"] == "failed")
    assert bad["id"] == failed and bad["hint"] == "Do this."
    assert all(s["status"] == "not_run" for s in got["last_test"]["stages"][[s["id"] for s in got["last_test"]["stages"]].index(failed) + 1:])


def test_a_failed_authentication_blocks_further_tests_until_the_credentials_change(world):
    cid = world.create().json()["connection_id"]
    world.runtime.results.append(failed_result("authentication", "authentication", "AUTH_REJECTED"))
    first = world.call("POST", f"/{cid}/test", 1).json()
    assert first["status"] == "authentication_failed" and first["can_test"] is False and first["test_blocked"]["code"] == "AUTH_RETRY_BLOCKED"
    advance(world, 3600)                                                           # time does not unblock: only new credentials do
    blocked = world.call("POST", f"/{cid}/test", 1)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "AUTH_RETRY_BLOCKED" and len(world.runtime.sent) == 1
    keep = {k: v for k, v in EBO.items() if k != "password"}
    world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO 2", "building_code": "MAIN", "values": keep})          # a rename must not clear the lock
    assert world.call("POST", f"/{cid}/test", 1).status_code == 409
    world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO 2", "building_code": "MAIN", "values": {**keep, "password": "Corrected-Pw-1!"}})
    assert world.call("GET", f"/{cid}", 1).json()["can_test"] is True
    assert world.call("POST", f"/{cid}/test", 1).status_code == 200 and len(world.runtime.sent) == 2
    assert world.runtime.sent[1]["secrets"] == {"password": "Corrected-Pw-1!"}


def test_a_changed_user_name_alone_also_unblocks_authentication(world):
    cid = world.create().json()["connection_id"]
    world.runtime.results.append(failed_result("authentication", "authentication", "AUTH_REJECTED"))
    world.call("POST", f"/{cid}/test", 1)
    keep = {k: v for k, v in EBO.items() if k != "password"}
    world.call("PUT", f"/{cid}", 1, {"name": "Lab EBO", "building_code": "MAIN", "values": {**keep, "username": "other-user"}})
    advance(world, 20)                       # only the short cooldown after a test remains
    assert world.call("GET", f"/{cid}", 1).json()["can_test"] is True


def test_tests_are_rate_limited_so_a_double_click_cannot_hammer_the_building_system(world):
    cid = world.create().json()["connection_id"]
    assert world.call("POST", f"/{cid}/test", 1).status_code == 200
    soon = world.call("POST", f"/{cid}/test", 1)
    assert soon.status_code == 429 and soon.json()["detail"]["code"] == "TEST_TOO_SOON" and int(soon.headers["Retry-After"]) >= 1
    assert len(world.runtime.sent) == 1
    advance(world, 6)
    assert world.call("POST", f"/{cid}/test", 1).status_code == 200
    world.runtime.results.append(failed_result("tcp", "network", "TCP_REFUSED"))
    advance(world, 6)
    world.call("POST", f"/{cid}/test", 1)
    advance(world, 6)
    assert world.call("POST", f"/{cid}/test", 1).status_code == 429          # after a failure the wait is longer
    advance(world, 10)
    assert world.call("POST", f"/{cid}/test", 1).status_code == 200


def test_a_result_for_a_configuration_that_changed_during_the_test_is_not_recorded(world, monkeypatch):
    cid = world.create().json()["connection_id"]
    original = world.runtime.__call__

    async def edits_meanwhile(settings, prepared):
        world.store.rows[cid]["config_version"] += 1
        return ok_result()
    monkeypatch.setattr(api, "_ask_runtime", edits_meanwhile)
    got = world.call("POST", f"/{cid}/test", 1)
    assert got.status_code == 200 and got.json()["status"] == "untested" and world.store.tests == []


def test_the_runtime_must_be_configured_to_test(world, monkeypatch):
    cid = world.create().json()["connection_id"]
    monkeypatch.delenv("ANZMA_RUNTIME_OPERATOR_TOKEN")
    got = world.call("POST", f"/{cid}/test", 1)
    assert got.status_code == 503 and got.json()["detail"]["code"] == "RUNTIME_NOT_CONFIGURED"
    assert world.call("GET", "/profiles", 1).json()["runtime_configured"] is False
    assert world.call("GET", f"/{cid}", 1).json()["status"] == "untested"


def test_history_is_limited_and_newest_first(world):
    cid = world.create().json()["connection_id"]
    for _ in range(25):
        advance(world, 60)
        world.call("POST", f"/{cid}/test", 1)
    history = world.call("GET", f"/{cid}", 1).json()["history"]
    assert len(history) == 20 and history[0]["test_id"] > history[-1]["test_id"]


# ------------------------------------------------------------------------------------------------ the HTTP call to the runtime (loopback fake)
class FakeRuntime(BaseHTTPRequestHandler):
    mode, seen = "ok", []

    def log_message(self, *a):
        return

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeRuntime.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        mode = FakeRuntime.mode
        if mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/x")
            self.end_headers()
            return
        status, payload = {"ok": (200, ok_result()), "401": (401, {"detail": {"code": "OPERATOR_AUTH_INVALID"}}),
                           "429": (429, {"detail": {"code": "OPERATOR_AUTH_RATE_LIMITED"}}), "busy": (503, {"detail": {"code": "RUNTIME_BUSY"}}),
                           "weird": (200, {"hello": "world"}), "500": (500, {"detail": {"code": "RUNTIME_ERROR", "message": "secret path /x"}})}.get(mode, (200, None))
        raw = b"not json" if mode == "garbage" else (b"x" * (api.MAX_RUNTIME_RESPONSE_BYTES + 10) if mode == "huge" else json.dumps(payload).encode())
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def runtime_server(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeRuntime)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    FakeRuntime.seen, FakeRuntime.mode = [], "ok"
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_TOKEN", "t" * 40)
    yield server
    server.shutdown()


def test_the_runtime_call_sends_the_bearer_and_exact_body_and_maps_every_failure(runtime_server):
    import asyncio
    from app.boxes.config.api import config_box
    settings = config_box().connectors()
    prepared = {"adapter_id": "anzma.ebo-ews", "settings": {"base_url": "https://h"}, "secrets": {"password": PASSWORD}}
    result = asyncio.run(api._ask_runtime(settings, prepared))
    assert result["ok"] is True
    sent = FakeRuntime.seen[0]
    assert (sent["path"], sent["auth"]) == ("/v1/connection-tests", "Bearer " + "t" * 40)
    assert sent["body"] == {"adapter_id": "anzma.ebo-ews", "settings": {"base_url": "https://h"}, "secrets": {"password": PASSWORD}}
    from fastapi import HTTPException
    expected = {"401": "RUNTIME_AUTH_FAILED", "429": "RUNTIME_AUTH_FAILED", "busy": "RUNTIME_BUSY", "weird": "RUNTIME_UNAVAILABLE",
                "garbage": "RUNTIME_UNAVAILABLE", "huge": "RUNTIME_UNAVAILABLE", "500": "RUNTIME_UNAVAILABLE", "redirect": "RUNTIME_UNAVAILABLE"}
    for mode, code in expected.items():
        FakeRuntime.mode = mode
        with pytest.raises(HTTPException) as err:
            asyncio.run(api._ask_runtime(settings, prepared))
        assert err.value.status_code == 503 and err.value.detail["code"] == code, mode
        assert "secret path" not in json.dumps(err.value.detail) and PASSWORD not in json.dumps(err.value.detail)
    assert len(FakeRuntime.seen) == 1 + len(expected)         # a redirect is not followed


def test_an_unreachable_runtime_is_a_sanitised_503(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.boxes.config.api import config_box
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANZMA_RUNTIME_OPERATOR_TOKEN", "t" * 40)
    with pytest.raises(HTTPException) as err:
        asyncio.run(api._ask_runtime(config_box().connectors(), {"adapter_id": "a", "settings": {}, "secrets": {"password": PASSWORD}}))
    assert err.value.detail["code"] == "RUNTIME_UNAVAILABLE" and PASSWORD not in json.dumps(err.value.detail)


def test_runtime_settings_reject_unsafe_urls_and_short_tokens(monkeypatch):
    from app.boxes.config.impl import settings as s
    env = {"ANZMA_RUNTIME_OPERATOR_TOKEN": "short"}
    assert s.load_connector_settings(env).runtime_token == ""
    for url in ("ftp://x", "http://runtime.internal:18113", "http://u:p@127.0.0.1:1", "https://h/path", "https://h?x=1"):
        assert s.load_connector_settings({"ANZMA_RUNTIME_OPERATOR_URL": url}).runtime_url == "", url
    assert s.load_connector_settings({"ANZMA_RUNTIME_OPERATOR_URL": "http://127.0.0.1:18113/"}).runtime_url == "http://127.0.0.1:18113"
    assert s.load_connector_settings({"ANZMA_RUNTIME_OPERATOR_URL": "http://runtime:18113", "ANZMA_RUNTIME_OPERATOR_ALLOW_HTTP_HOSTS": "runtime"}).runtime_url
    assert "t" * 40 not in repr(s.load_connector_settings({"ANZMA_RUNTIME_OPERATOR_TOKEN": "t" * 40}))


def test_every_status_the_classifier_can_return_is_allowed_by_the_migration_checks():
    """Regression: 032 once omitted connection_lost from bms_connection_tests.status, so a failure after an earlier success could not be stored."""
    import re
    ddl = (Path(__file__).resolve().parents[2] / "db/migrations/032_bms_connections.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in ddl.splitlines() if not line.lstrip().startswith("--"))
    def allowed(table):
        block = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);", code, re.S).group(1)
        return set(re.findall(r"'([a-z_]+)'", re.search(r"status\s+TEXT NOT NULL(?: DEFAULT '[a-z_]+')? CHECK\s*\(status\s+IN\s*\((.*?)\)\)", block, re.S).group(1)))
    tests_ok, conn_ok = allowed("bms_connection_tests"), allowed("bms_connections")
    produced = set()
    for previous in conns.STATUSES:
        for result in (ok_result(), ok_result(warnings=("tls",)), *(failed_result(stage_id, category, "X") for stage_id, category in [
                ("configuration", "configuration"), ("destination", "policy"), ("dns", "network"), ("tcp", "network"), ("tls", "tls"),
                ("authentication", "authentication"), ("protocol", "protocol"), ("read_service", "authorization")])):
            produced.add(conns.classify(result, previous, {})["status"])
    assert "connection_lost" in produced and "untested" not in produced
    assert produced <= tests_ok, produced - tests_ok          # every outcome can be stored in the history
    assert produced <= conn_ok and conn_ok - {"untested"} == tests_ok    # and the two tables agree (untested is a state, not an outcome)
