"""G2: manifest registration (source key, scope ingest:manifest) and the read-only connector status / mapping review.
The box runs over an in-memory stand-in for the DB box functions (no database); the routes run behind the real Identity
middleware and the real rbac policy over a fake Identity box. The SQL itself is proved by
tests/integration/test_connector_manifests_status.py."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.api import connector_status_api, ingestion_api  # noqa: E402
from app.api.auth_middleware import create_middleware  # noqa: E402
from app.boxes.db import api as db_api  # noqa: E402
from app.boxes.identity import api as identity_api  # noqa: E402
from app.boxes.identity.impl import rbac  # noqa: E402
from app.boxes.ingestion.api import IngestionError, ingestion_box, register_manifest_on  # noqa: E402
from app.boxes.ingestion.impl import batches  # noqa: E402
from fakes.identity import FakeIdentity  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = json.loads((ROOT / "connectors" / "reference_rest" / "manifest.json").read_text(encoding="utf-8"))
AUTH = "Bearer azk_0123456789ab_" + "A" * 40
T0 = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
SECRETS = ("azk_", "SUPERSECRET", "password", "ciphertext")


# ------------------------------------------------------------------------------------------------ in-memory DB box stand-in
class World:
    """Two buildings, one source each, one inventory snapshot each; the manifest table; a log of commits."""

    def __init__(self):
        self.manifests, self.log = {}, []
        self.sources = [
            {"source_id": 1, "building_id": 5, "source_code": "SRC-MAIN", "building_code": "MAIN", "status": "ACTIVE",
             "connector_name": "anzma.reference-rest", "connector_version": "0.1.0", "last_received_at": T0,
             "last_success_at": T0, "last_error_at": T0,
             "last_error": "ASSET_UNRESOLVED: external id X with key azk_aaaaaaaaaaaa_SUPERSECRET not mapped",
             "liveness_state": "ALIVE", "liveness_reason_code": "OK", "liveness_evaluated_at": T0, "liveness_age_seconds": 30,
             "capabilities": ["history.events"]},
            {"source_id": 2, "building_id": 6, "source_code": "SRC-ANNEX", "building_code": "ANNEX", "status": "DISABLED",
             "connector_name": "other", "connector_version": "1.0.0", "last_received_at": None, "last_success_at": None,
             "last_error_at": None, "last_error": None, "liveness_state": None, "liveness_reason_code": None,
             "liveness_evaluated_at": None, "liveness_age_seconds": None, "capabilities": None}]
        # per source: 3 points on devices D1 (mapped) and D2 (unmapped)
        self.points = {1: [("P1", "D1"), ("P2", "D1"), ("P3", "D2")], 2: [("Q1", "E1")]}
        self.mapped = {1: {"D1": ("AHU-1", "Air handler", "HVAC")}, 2: {}}


def install(monkeypatch, world: World):
    monkeypatch.setattr(db_api, "manifests_schema_ready", lambda cur: True)
    monkeypatch.setattr(db_api, "inventory_schema_ready", lambda cur: True)

    def register(cur, doc, by):
        key = (doc["id"], doc["version"])
        if key not in world.manifests:
            world.manifests[key] = {"doc": doc, "by": by}
            return "created"
        return "replay" if world.manifests[key]["doc"] == doc else "conflict"
    monkeypatch.setattr(db_api, "register_manifest_row", register)

    def row(doc):
        return {"adapter_id": doc["id"], "version": doc["version"], "manifest": doc, "registered_at": T0}
    monkeypatch.setattr(db_api, "get_manifest_row", lambda cur, a, v: next(
        (row(m["doc"]) for (i, ver), m in sorted(world.manifests.items()) if i == a and v in (None, ver)), None))
    monkeypatch.setattr(db_api, "list_manifest_rows", lambda cur: [row(m["doc"]) for _, m in sorted(world.manifests.items())])
    monkeypatch.setattr(db_api, "source_status_rows", lambda cur, ids, code: [
        s for s in world.sources if (ids is None or s["building_id"] in ids) and code in (None, s["source_code"])])
    monkeypatch.setattr(db_api, "latest_snapshot", lambda cur, sid, origin: None if origin != "live_customer_site" else {
        "snapshot_pk": sid, "snapshot_id": f"snap-{sid}", "generated_at": T0, "evidence_origin": origin, "scope": "local_server",
        "complete": True, "local_coverage": "complete", "site_coverage": "not_assessed", "authority": "authoritative_local",
        "asset_count": 2, "point_count": len(world.points[sid])})

    def counts(cur, sid, pk):
        pts = world.points[sid]
        return {"assets": 2, "assets_mapped": len(world.mapped[sid]), "points": len(pts),
                "points_mapped": sum(1 for _, d in pts if d in world.mapped[sid])}
    monkeypatch.setattr(db_api, "mapping_counts", counts)

    def review(cur, sid, pk, mapped, limit, offset):
        rows = []
        for pid, dev in sorted(world.points[sid]):
            m = world.mapped[sid].get(dev)
            if mapped is None or mapped == (m is not None):
                rows.append({"point_id": pid, "name": f"name {pid}", "data_type": "float", "unit": "C", "asset_external_id": dev,
                             "asset_code": m[0] if m else None, "asset_name": m[1] if m else None, "system_code": m[2] if m else None})
        return len(rows), rows[offset:offset + limit]
    monkeypatch.setattr(db_api, "mapping_review_points", review)


class Cur:
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Conn:
    def __init__(self, world): self.world = world
    def cursor(self): return Cur()
    def commit(self): self.world.log.append("commit")
    def rollback(self): self.world.log.append("rollback")
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


class Db:
    def __init__(self, world): self.world = world
    def connection(self, **_): return Conn(self.world)


class Limiter:
    def __init__(self, wait=None): self.wait = wait
    def retry_after(self, key): return self.wait


@pytest.fixture
def world(monkeypatch):
    w = World()
    install(monkeypatch, w)
    monkeypatch.setattr(batches, "authenticate", lambda cur, a: {"source_id": 1, "source_code": "SRC-MAIN",
                                                                  "scopes": ["ingest:manifest"]})
    return w


def box(world, limiter=None):
    return ingestion_box(Db(world), limiter or Limiter())


# ------------------------------------------------------------------------------------------------ manifest registration
def test_register_stores_then_replays_then_refuses_a_different_document(world):
    b = box(world)
    first = b.register_manifest(AUTH, dict(REFERENCE))
    assert not first.replay and first.manifest["id"] == "anzma.reference-rest" and first.manifest["registered_at"].endswith("Z")
    assert world.manifests[("anzma.reference-rest", "0.1.0")]["by"] == 1
    assert b.register_manifest(AUTH, dict(REFERENCE)).replay
    with pytest.raises(IngestionError) as err:
        b.register_manifest(AUTH, {**REFERENCE, "capabilities": ["history.events", "history.read"]})
    assert (err.value.status, err.value.code) == (409, "MANIFEST_VERSION_CONFLICT")
    assert world.manifests[("anzma.reference-rest", "0.1.0")]["doc"] == REFERENCE   # never overwritten


def test_register_needs_the_manifest_scope(world, monkeypatch):
    monkeypatch.setattr(batches, "authenticate", lambda cur, a: {"source_id": 1, "source_code": "S", "scopes": ["ingest:inventory"]})
    with pytest.raises(IngestionError) as err:
        box(world).register_manifest(AUTH, dict(REFERENCE))
    assert (err.value.status, err.value.code) == (403, "SCOPE_DENIED") and world.manifests == {}


def test_register_key_errors_and_rate_limit_come_through_typed(world, monkeypatch):
    def refuse(cur, a):
        raise IngestionError(401, "AUTH_MISSING", "A source API key is required.")
    monkeypatch.setattr(batches, "authenticate", refuse)
    with pytest.raises(IngestionError) as err:
        box(world).register_manifest(None, dict(REFERENCE))
    assert err.value.code == "AUTH_MISSING" and world.manifests == {}
    monkeypatch.undo()
    install(monkeypatch, world)
    monkeypatch.setattr(batches, "authenticate", lambda cur, a: {"source_id": 1, "source_code": "S", "scopes": ["ingest:manifest"]})
    with pytest.raises(IngestionError) as err:
        box(world, Limiter(wait=7)).register_manifest(AUTH, dict(REFERENCE))
    assert (err.value.status, err.value.retry_after) == (429, 7) and world.manifests == {}


@pytest.mark.parametrize("mutate", [
    lambda m: m.update(extra="x"), lambda m: m.pop("capabilities"), lambda m: m.update(id="Bad Id"),
    lambda m: m.update(capabilities=["has space"]), lambda m: m.update(vendor="x" * 81), lambda m: m.update(api_contract="x/1"),
    lambda m: m.update(supported_domains="access_control"), lambda m: m.update(version="1.0")])
def test_an_invalid_manifest_is_a_422_and_nothing_is_stored(world, mutate):
    doc = dict(REFERENCE)
    mutate(doc)
    with pytest.raises(IngestionError) as err:
        box(world).register_manifest(AUTH, doc)
    assert (err.value.status, err.value.code) == (422, "MANIFEST_INVALID") and world.manifests == {}


def test_a_non_object_manifest_is_refused(world):
    with pytest.raises(IngestionError) as err:
        box(world).register_manifest(AUTH, ["nope"])
    assert err.value.code == "MANIFEST_INVALID"


def test_provisioning_entry_registers_without_a_key(world):
    out = register_manifest_on(Cur(), dict(REFERENCE))
    assert not out.replay and world.manifests[("anzma.reference-rest", "0.1.0")]["by"] is None
    assert register_manifest_on(Cur(), dict(REFERENCE)).replay


def test_get_manifest_names_an_empty_table_with_a_typed_error(world):
    with pytest.raises(IngestionError) as err:
        box(world).get_manifest("anzma.reference-rest")
    assert (err.value.status, err.value.code) == (404, "MANIFEST_NOT_REGISTERED")
    b = box(world)
    b.register_manifest(AUTH, dict(REFERENCE))
    assert b.get_manifest("anzma.reference-rest")["capabilities"] == ["history.events"]
    assert [m["id"] for m in b.list_manifests()] == ["anzma.reference-rest"]


def test_a_missing_table_is_a_typed_503(world, monkeypatch):
    monkeypatch.setattr(db_api, "manifests_schema_ready", lambda cur: False)
    for call in (lambda b: b.get_manifest("x"), lambda b: b.list_manifests(), lambda b: b.register_manifest(AUTH, dict(REFERENCE)),
                 lambda b: b.source_status(building_ids=None)):
        with pytest.raises(IngestionError) as err:
            call(box(world))
        assert err.value.status == 503 and err.value.code.endswith("SCHEMA_NOT_APPLIED")


# ------------------------------------------------------------------------------------------------ status and review (box)
def walk(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk(v, f"{path}.{k}")
            yield f"{path}.{k}", k
    elif isinstance(value, list):
        for v in value:
            yield from walk(v, path)


def assert_no_secret(payload):
    text = json.dumps(payload)
    assert not any(s.lower() in text.lower() for s in SECRETS), text
    banned = {"key", "token", "secret", "password", "credential", "credential_id", "key_hash", "key_prefix", "metadata", "last_error"}
    assert not {k for _, k in walk(payload)} & banned


def test_status_shows_the_facts_and_never_the_error_text_or_a_secret(world):
    main, annex = box(world).source_status(building_ids=None)
    assert main["source_code"] == "SRC-MAIN" and main["enabled"] is True and main["building_code"] == "MAIN"
    assert main["adapter"] == {"name": "anzma.reference-rest", "version": "0.1.0", "capabilities": ["history.events"]}
    assert main["last_error_category"] == "ASSET_UNRESOLVED" and main["liveness"]["state"] == "ALIVE"
    live = main["inventory"]["live_customer_site"]
    assert live["assets"] == {"total": 2, "mapped": 1, "unmapped": 1} and live["points"] == {"total": 3, "mapped": 2, "unmapped": 1}
    assert main["inventory"]["lab_restored_backup"] is None
    assert annex["enabled"] is False and annex["liveness"] is None and annex["last_error_category"] is None
    assert_no_secret([main, annex])


def test_mapping_review_lists_points_with_their_device_and_the_unmapped_ones(world):
    out = box(world).mapping_review("SRC-MAIN", building_ids=None)
    assert out["read_only"] is True and out["total"] == 3 and out["snapshot"]["snapshot_id"] == "snap-1"
    by_id = {i["point_id"]: i for i in out["items"]}
    assert by_id["P1"]["device"] == {"asset_code": "AHU-1", "name": "Air handler", "system": "HVAC"} and by_id["P1"]["mapped"]
    assert by_id["P3"]["device"] is None and by_id["P3"]["mapped"] is False and by_id["P3"]["source_device_id"] == "D2"
    only = box(world).mapping_review("SRC-MAIN", building_ids=None, status="unmapped")
    assert [i["point_id"] for i in only["items"]] == ["P3"] and only["points"]["unmapped"] == 1
    page = box(world).mapping_review("SRC-MAIN", building_ids=None, limit=2)
    assert len(page["items"]) == 2 and page["next_offset"] == 2
    assert_no_secret([out, only, page])


def test_mapping_review_without_a_snapshot_is_empty_not_an_error(world):
    out = box(world).mapping_review("SRC-MAIN", building_ids=None, evidence_origin="lab_restored_backup")
    assert out["snapshot"] is None and out["items"] == [] and out["total"] == 0


@pytest.mark.parametrize("kw, code", [({"evidence_origin": "x"}, "EVIDENCE_ORIGIN_INVALID"), ({"status": "x"}, "STATUS_INVALID"),
                                      ({"limit": 0}, "PAGINATION_INVALID"), ({"limit": 501}, "PAGINATION_INVALID"),
                                      ({"offset": -1}, "PAGINATION_INVALID")])
def test_mapping_review_validates_its_inputs(world, kw, code):
    with pytest.raises(IngestionError) as err:
        box(world).mapping_review("SRC-MAIN", building_ids=None, **kw)
    assert (err.value.status, err.value.code) == (422, code)


def test_building_scope_is_applied_and_an_out_of_scope_source_is_not_found(world):
    assert [s["source_code"] for s in box(world).source_status(building_ids=frozenset({5}))] == ["SRC-MAIN"]
    assert box(world).source_status(building_ids=frozenset()) == []
    for unknown in ("SRC-ANNEX", "NOPE"):        # out of scope and unknown look the same
        with pytest.raises(IngestionError) as err:
            box(world).mapping_review(unknown, building_ids=frozenset({5}))
        assert (err.value.status, err.value.code) == (404, "SOURCE_NOT_FOUND")


# ------------------------------------------------------------------------------------------------ HTTP: auth, role, scope
def principal(n):
    return identity_api.Principal("user", n, f"u{n}@example.test", "U", 5)


def authz(user_id, permissions, *scopes):
    return rbac.Authorization(user_id, f"u{user_id}@example.test", frozenset(permissions), tuple(scopes), (),
                              {p: tuple(scopes) for p in permissions})


class RbacIdentity(FakeIdentity):
    """The real policy table and scope narrowing (as authorize_request does), over scripted users."""

    def __init__(self, users):
        super().__init__(principals={f"t{n}": principal(n) for n in users})
        self.users = users

    async def authorize_request(self, principal, *, method, path, query_params, client_ip, read_json):
        a = self.users[principal.user_id]
        denied = rbac.permission_denial(a, method, path)
        if denied is None:
            a = a.for_permissions([rbac.route_permission(method, path)])
        return identity_api.AccessDecision(denied, False, a, None)


USERS = {
    1: authz(1, {"*"}, rbac.Scope(None, None)),                               # Administrator
    2: authz(2, {"sources.view"}, rbac.Scope(5, None)),                       # operator of building 5
    3: authz(3, {"sources.view"}, rbac.Scope(5, "HVAC")),                     # one system of building 5 only
    4: authz(4, {"dashboard.view"}, rbac.Scope(5, None)),                     # wrong role: no sources.view
    5: authz(5, {"sources.view"}, rbac.Scope(6, None)),                       # operator of building 6
}


@pytest.fixture
def client(world):
    app = FastAPI()
    app.middleware("http")(create_middleware(RbacIdentity(USERS)))
    app.include_router(connector_status_api.create_router(box(world)))
    return TestClient(app)


def get(client, path, user=None):
    return client.get(path, headers={"Authorization": f"Bearer t{user}"} if user else {})


PATHS = ["/api/v1/connectors", "/api/v1/connectors/manifests", "/api/v1/connectors/SRC-MAIN/status",
         "/api/v1/connectors/SRC-MAIN/mapping-review"]


@pytest.mark.parametrize("path", PATHS)
def test_no_credentials_is_401(client, path):
    assert get(client, path).status_code == 401


@pytest.mark.parametrize("path", PATHS)
def test_a_role_without_sources_view_is_403(client, path):
    assert get(client, path, 4).status_code == 403


@pytest.mark.parametrize("path", PATHS)
def test_a_system_restricted_scope_is_403_because_one_source_feeds_several_systems(client, path):
    got = get(client, path, 3)
    assert got.status_code == 403 and got.json()["detail"]["code"] == "AUTH_FORBIDDEN"


def test_an_administrator_sees_every_building(client):
    got = get(client, "/api/v1/connectors", 1)
    assert got.status_code == 200 and [s["source_code"] for s in got.json()["items"]] == ["SRC-MAIN", "SRC-ANNEX"]
    assert get(client, "/api/v1/connectors/SRC-ANNEX/status", 1).status_code == 200
    assert get(client, "/api/v1/connectors/SRC-ANNEX/mapping-review", 1).json()["total"] == 1


def test_an_operator_sees_only_the_sources_of_their_own_building(client):
    assert [s["source_code"] for s in get(client, "/api/v1/connectors", 2).json()["items"]] == ["SRC-MAIN"]
    assert get(client, "/api/v1/connectors/SRC-MAIN/status", 2).status_code == 200
    assert [s["source_code"] for s in get(client, "/api/v1/connectors", 5).json()["items"]] == ["SRC-ANNEX"]
    for path in ("/api/v1/connectors/SRC-ANNEX/status", "/api/v1/connectors/SRC-ANNEX/mapping-review"):
        got = get(client, path, 2)
        assert got.status_code == 404 and got.json()["detail"]["code"] == "SOURCE_NOT_FOUND"
    # an unknown source answers exactly like one in another building (no existence oracle)
    assert get(client, "/api/v1/connectors/NOPE/status", 2).json() == get(client, "/api/v1/connectors/SRC-ANNEX/status", 2).json()


def test_every_response_is_free_of_secrets(client):
    for user in (1, 2):
        for path in PATHS:
            got = get(client, path, user)
            assert got.status_code == 200
            assert_no_secret(got.json())


def test_http_errors_are_typed_and_bad_input_is_refused(client):
    assert get(client, "/api/v1/connectors/SRC-MAIN/mapping-review?limit=0", 1).json()["detail"]["code"] == "PAGINATION_INVALID"
    assert get(client, "/api/v1/connectors/SRC-MAIN/mapping-review?status=zzz", 1).status_code == 422
    assert get(client, "/api/v1/connectors/-bad/status", 1).status_code == 403   # no policy matches: fails closed


def test_only_get_routes_exist_here_so_nothing_can_be_saved(client):
    for method in (client.post, client.put, client.patch, client.delete):   # no write policy exists: refused before any handler
        assert method("/api/v1/connectors/SRC-MAIN/mapping-review", headers={"Authorization": "Bearer t1"}).status_code == 403


def test_with_authentication_off_everything_is_visible_like_the_other_routes(world):
    app = FastAPI()
    app.include_router(connector_status_api.create_router(box(world)))
    assert len(TestClient(app).get("/api/v1/connectors").json()["items"]) == 2


# ------------------------------------------------------------------------------------------------ HTTP: POST /api/v1/ingest/manifests
def ingest_client(world, limiter=None):
    app = FastAPI()
    real = box(world, limiter)
    app.include_router(ingestion_api.create_router(real))
    app.exception_handler(RequestValidationError)(ingestion_api.request_validation_handler(real))
    return TestClient(app)


def test_post_manifest_201_then_200_replay_then_409(world):
    c = ingest_client(world)
    first = c.post("/api/v1/ingest/manifests", json=REFERENCE, headers={"Authorization": AUTH})
    assert first.status_code == 201 and first.json()["id"] == "anzma.reference-rest" and "idempotent-replay" not in first.headers
    again = c.post("/api/v1/ingest/manifests", json=REFERENCE, headers={"Authorization": AUTH})
    assert again.status_code == 200 and again.headers["idempotent-replay"] == "true"
    clash = c.post("/api/v1/ingest/manifests", json={**REFERENCE, "vendor": "other"}, headers={"Authorization": AUTH})
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "MANIFEST_VERSION_CONFLICT"
    bad = c.post("/api/v1/ingest/manifests", json={**REFERENCE, "extra": 1}, headers={"Authorization": AUTH})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "MANIFEST_INVALID"


def test_post_manifest_without_a_source_key_is_401_and_a_user_token_is_not_a_key(world, monkeypatch):
    def refuse(cur, a):
        raise IngestionError(401, "AUTH_MISSING" if not a else "AUTH_INVALID", "key")
    monkeypatch.setattr(batches, "authenticate", refuse)
    c = ingest_client(world)
    assert c.post("/api/v1/ingest/manifests", json=REFERENCE).status_code == 401
    assert c.post("/api/v1/ingest/manifests", json=REFERENCE, headers={"Authorization": "Bearer t1"}).status_code == 401
    assert world.manifests == {}


def test_post_manifest_body_is_capped_before_anything_else(world):
    class Spy:
        calls = []
        def register_manifest(self, *a): self.calls.append(a)
    app = FastAPI()
    app.include_router(ingestion_api.create_router(Spy()))
    got = TestClient(app).post("/api/v1/ingest/manifests", content=b"x" * (5 * 1024 * 1024 + 1), headers={"Authorization": AUTH})
    assert got.status_code == 413 and got.json()["error"]["code"] == "MANIFEST_TOO_LARGE" and Spy.calls == []
