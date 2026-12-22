"""Contract of the Ingestion box (api.py): the real implementation over a scripted fake database (no connection is ever
made) and the fake in tests/fakes/ingestion.py. The wire tests drive the real router and compare status, body and
headers with the step-4 characterisation goldens (read only, never re-recorded): the ingest 1.0 contract is unchanged."""
import inspect
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.api import ingestion_api  # noqa: E402  (the HTTP edge of this box, for the wire test)
from app.boxes.ingestion import api  # noqa: E402
from app.boxes.ingestion.impl.batches import json_hash  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[2] / "characterisation" / "golden"
BATCH_ID = "4f1c1f0e-3b0a-4a54-9f55-0d6a5f0a7c11"
TOKEN = "azk_0123456789ab_" + "A" * 40
SECRET = "hunter2"


def golden(name: str, case: str) -> dict:
    return json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))[case]


# ---- a scripted database: fetchone() is answered by the last SQL executed, nothing is ever connected ----
class Cursor:
    def __init__(self, rules, log):
        self.rules, self.log, self.sql = rules, log, ""

    def execute(self, sql, params=None):
        self.sql = " ".join(sql.split())
        self.log.append(self.sql)

    def fetchone(self):
        for needle, row in self.rules:
            if needle in self.sql:
                return row
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Conn:
    def __init__(self, rules, log):
        self.cur, self.commits, self.closed = Cursor(rules, log), 0, False

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ScriptedDb:
    def __init__(self, rules):
        self.rules, self.log, self.conns = rules, [], []

    def connection(self, *, connect_timeout: int = 5):
        self.conns.append(Conn(self.rules, self.log))
        return self.conns[-1]


class Limiter:
    def __init__(self, wait=None):
        self.wait, self.keys = wait, []

    def retry_after(self, key):
        self.keys.append(key)
        return self.wait


def credential(**over):
    return {"credential_id": 1, "source_id": 1, "key_hash": sha256(TOKEN.encode()).hexdigest(),
            "scopes": ["ingest:telemetry"], "revoked_at": None, "expires_at": None, "source_code": "SRC-1",
            "building_id": 1, "status": "ACTIVE", "max_backdate_days": 90, **over}


def rules(previous=None, stored=None, schema=True, **over):
    return [("to_regclass('public.data_sources')", {"sources": 1, "unmapped": 1} if schema else {"sources": None, "unmapped": None}),
            ("FROM source_credentials c JOIN data_sources", over.get("credential", credential())),
            ("SELECT building_id FROM buildings", {"building_id": 1}),
            ("SELECT * FROM ingestion_batches", previous),
            ("FOR UPDATE", {"source_id": 1}),
            ("RETURNING ingestion_batch_id", {"ingestion_batch_id": 9}),
            ("SELECT a.asset_id, a.system_type_id FROM assets a", {"asset_id": 3, "system_type_id": 2}),
            ("FROM metric_types m", {"metric_id": 5, "unit": "C", "min_plausible": None, "max_plausible": None,
                                     "compatible": True}),
            ("INSERT INTO telemetry_records", {"telemetry_id": 4670}),
            ("SELECT response_payload FROM ingestion_batches", stored)]


def payload(value=12.5):
    now = datetime.now(timezone.utc)
    return {"contract_version": "1.0", "batch_id": BATCH_ID, "sent_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": {"source_code": "SRC-1", "connector": {"name": "contract", "version": "1"}},
            "building_code": "MAIN-TOWER",
            "records": [{"record_type": "telemetry", "asset": {"asset_code": "HVAC-AHU-01"},
                         "observed_at": (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "metric_code": "temperature", "value": value, "unit": "C"}]}


def client(box) -> TestClient:
    app = FastAPI()
    app.include_router(ingestion_api.create_router(box))
    app.exception_handler(RequestValidationError)(ingestion_api.request_validation_handler(box))
    return TestClient(app)


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def seen(response) -> dict:
    """Status, content-type, Idempotent-Replay and body, with the volatile received_at as the goldens have it."""
    body = response.json()
    if "received_at" in body:
        body["received_at"] = "<now>"
    return {"status": response.status_code, "body": body,
            "headers": {k: response.headers[k] for k in ("content-type", "idempotent-replay") if k in response.headers}}


def real(db=None, limiter=None, **kw):
    return api.ingestion_box(db or ScriptedDb(rules(**kw)), limiter or Limiter())


def stored_accepted():
    done = golden("POST_api_v1_ingest_batches", "source-key-accepted")["body"]
    return {**done, "received_at": "2026-12-10T08:00:00.000000Z"}


# ---- the contract itself ----
def test_contract_version_and_protocol_shape():
    assert api.CONTRACT_VERSION == "1.6.0"
    shape = {n: list(inspect.signature(getattr(api.IngestAPI, n)).parameters)
             for n in ("ingest_batch", "authenticate_key", "get_batch", "create_event", "health")}
    assert shape == {"ingest_batch": ["self", "authorization", "body", "batch_id"],
                     "authenticate_key": ["self", "authorization"],
                     "get_batch": ["self", "authorization", "batch_id"],
                     "create_event": ["self", "asset_id", "event_type", "ts", "severity", "details"],
                     "health": ["self"]}
    assert list(inspect.signature(api.AdmissionLimiter.retry_after).parameters) == ["self", "key"]
    assert list(inspect.signature(api.asset_identity).parameters) == ["cursor"]


@pytest.fixture(params=["real", "fake"])
def box(request):
    return real() if request.param == "real" else FakeIngest()


def test_a_missing_key_is_the_typed_ingestion_error_on_both(box):
    with pytest.raises(api.IngestionError) as err:
        box.ingest_batch(None, payload(), batch_id=BATCH_ID)
    assert (err.value.status, err.value.code, err.value.retryable) == (401, "AUTH_MISSING", False)
    with pytest.raises(api.IngestionError) as err:
        box.get_batch(None, BATCH_ID)
    assert err.value.code == "AUTH_MISSING"


def test_health_is_plain_data_on_both(box):
    h = box.health()
    assert isinstance(h, dict) and h["box"] == "ingestion" and h["status"] == "ok" and h["checks"][0]["ok"]
    assert set(h) == {"box", "status", "contract_version", "checks"} and h["contract_version"] == "1.6.0"
    assert set(h["checks"][0]) == {"name", "ok", "latency_ms", "message"}


def test_health_reports_down_without_raising_and_names_only_the_type():
    for h in (real(FakeDb(down=True)).health(), real(**{"schema": False}).health(), FakeIngest(down=True).health()):
        assert h["status"] == "down" and not h["checks"][0]["ok"] and SECRET not in repr(h)
    assert real(FakeDb(down=True)).health()["checks"][0]["message"] == "DbUnavailable"


# ---- wire contract: same status, body and headers as the step-4 goldens ----
def test_wire_accepted_batch_equals_the_golden_and_commits_at_the_old_points():
    db, limiter = ScriptedDb(rules()), Limiter()
    r = client(api.ingestion_box(db, limiter)).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert seen(r) == golden("POST_api_v1_ingest_batches", "source-key-accepted")
    conn, = db.conns
    assert conn.commits == 2 and conn.closed          # after the credential check, and at the end
    assert limiter.keys == ["0123456789ab"]            # keyed by the key prefix, never the secret


def test_wire_replay_and_conflict_equal_the_goldens():
    body = payload()
    digest = json_hash(ingestion_api.IngestionBatch(**body).model_dump(mode="json"))
    replay = ScriptedDb(rules(previous={"payload_sha256": digest, "response_payload": stored_accepted()}))
    r = client(api.ingestion_box(replay, Limiter())).post("/api/v1/ingest/batches", json=body, headers=auth())
    assert seen(r) == golden("POST_api_v1_ingest_batches", "replay-same-batch")
    other = ScriptedDb(rules(previous={"payload_sha256": "0" * 64, "response_payload": stored_accepted()}))
    r = client(api.ingestion_box(other, Limiter())).post("/api/v1/ingest/batches", json=body, headers=auth())
    assert seen(r) == golden("POST_api_v1_ingest_batches", "conflict-same-id-new-content")
    assert other.conns[0].commits == 2                 # the old except-branch commit (last_used_at kept)


def test_wire_auth_and_validation_errors_equal_the_goldens():
    c = client(real())
    assert seen(c.post("/api/v1/ingest/batches", json=payload())) == golden("POST_api_v1_ingest_batches", "no-credentials")
    assert seen(c.post("/api/v1/ingest/batches", json=payload(), headers=auth("user-token"))) == \
        golden("POST_api_v1_ingest_batches", "user-token-is-not-a-source-key")
    assert seen(c.post("/api/v1/ingest/batches", json={"batch_id": "x"}, headers=auth())) == \
        golden("POST_api_v1_ingest_batches", "validation-bad-body")
    assert seen(c.get(f"/api/v1/ingest/batches/{BATCH_ID}")) == golden("GET_api_v1_ingest_batches_batch_id", "no-credentials")


def test_wire_get_batch_equals_the_goldens():
    found = client(real(stored={"response_payload": stored_accepted()}))
    assert seen(found.get(f"/api/v1/ingest/batches/{BATCH_ID}", headers=auth())) == \
        golden("GET_api_v1_ingest_batches_batch_id", "source-key")
    unknown = "00000000-0000-4000-8000-000000000000"
    r = client(real()).get(f"/api/v1/ingest/batches/{unknown}", headers=auth())
    assert seen(r) == golden("GET_api_v1_ingest_batches_batch_id", "unknown-batch")


def test_wire_rate_limit_is_429_with_retry_after_and_writes_nothing():
    db = ScriptedDb(rules())
    r = client(api.ingestion_box(db, Limiter(wait=7))).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert r.status_code == 429 and r.headers["retry-after"] == "7"
    assert r.json() == {"error": {"code": "RATE_LIMITED", "retryable": True,
                                  "message": "Ingestion rate limit exceeded; retry after the indicated delay."}}
    assert not any("INSERT" in s for s in db.log) and db.conns[0].commits == 1 and db.conns[0].closed


def test_wire_schema_not_applied_and_database_down_are_503_without_driver_text(caplog):
    r = client(real(schema=False)).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert r.status_code == 503 and r.json()["error"] == {
        "code": "INGESTION_SCHEMA_NOT_APPLIED", "retryable": False,
        "message": "Apply database migrations 006–008 before using Core ingestion."}
    assert r.json()["batch_id"] == BATCH_ID
    with caplog.at_level(logging.DEBUG):
        r = client(real(FakeDb(down=True))).post("/api/v1/ingest/batches", json=payload(), headers=auth())
        g = client(real(FakeDb(down=True))).get(f"/api/v1/ingest/batches/{BATCH_ID}", headers=auth())
    assert (r.status_code, r.json()["error"]["code"], r.json()["error"]["retryable"]) == (503, "SERVICE_UNAVAILABLE", True)
    assert (g.status_code, g.json()["error"]["message"]) == (503, "Database is unavailable.")
    assert SECRET not in r.text + g.text + caplog.text


BAD_BODY = {"batch_id": "x"}
KEY_OF_NOBODY = "azk_0123456789ab_" + "s" * 40


def test_wire_bad_body_with_an_unknown_well_formed_key_is_401_and_shows_no_field_names():
    good_body = client(real()).post("/api/v1/ingest/batches", json=payload(), headers=auth(KEY_OF_NOBODY))
    r = client(real()).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth(KEY_OF_NOBODY))
    assert seen(r) == seen(good_body)                      # same answer as an unknown key on a valid body
    assert (r.status_code, r.json()) == (401, {"error": {"code": "AUTH_INVALID", "retryable": False,
                                                          "message": "A valid source API key is required."}})
    assert "batch_id" not in r.text and "retry-after" not in r.headers


def test_wire_bad_body_with_a_valid_key_is_the_old_422_after_exactly_one_lookup_and_no_write():
    db, limiter = ScriptedDb(rules()), Limiter()
    r = client(api.ingestion_box(db, limiter)).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth())
    assert seen(r) == golden("POST_api_v1_ingest_batches", "validation-bad-body")
    assert len(db.conns) == 1 and db.conns[0].closed and db.conns[0].commits == 0
    assert [s for s in db.log if "INSERT" in s] == [] and sum("FROM source_credentials" in s for s in db.log) == 1
    assert limiter.keys == []                              # the check never consumes a rate-limit token


def test_wire_bad_body_with_a_revoked_key_gets_what_a_valid_body_gets_not_the_422():
    revoked = credential(revoked_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    r = client(real(credential=revoked)).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth())
    ok_body = client(real(credential=revoked)).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert r.status_code == 403 and seen(r) == seen(ok_body) and "batch_id" not in r.text


def test_wire_bad_body_without_a_key_or_with_a_malformed_key_never_touches_the_database():
    db = ScriptedDb(rules())
    c = client(api.ingestion_box(db, Limiter()))
    assert c.post("/api/v1/ingest/batches", json=BAD_BODY).json()["error"]["code"] == "AUTH_MISSING"
    assert c.post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth("nope")).json()["error"]["code"] == "AUTH_INVALID"
    assert db.conns == []


def test_wire_bad_body_while_the_database_is_down_is_the_503_envelope_without_driver_text(caplog):
    with caplog.at_level(logging.DEBUG):
        r = client(real(FakeDb(down=True))).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth())
    assert r.status_code == 503 and r.json() == {"error": {"code": "SERVICE_UNAVAILABLE", "retryable": True,
                                                            "message": "Database is unavailable; retry the same batch_id."}}
    assert "batch_id\": " not in r.text and SECRET not in r.text + caplog.text


def test_wire_bad_body_when_migrations_are_missing_is_503_not_422():
    r = client(real(schema=False)).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth())
    assert (r.status_code, r.json()["error"]["code"]) == (503, "INGESTION_SCHEMA_NOT_APPLIED")


def test_wire_bad_body_with_the_fake_asks_the_box_to_authenticate():
    fake = FakeIngest(fail_with=api.IngestionError(401, "AUTH_INVALID", "A valid source API key is required."))
    r = client(fake).post("/api/v1/ingest/batches", json=BAD_BODY, headers=auth())
    assert r.status_code == 401 and fake.calls == [("authenticate_key", f"Bearer {TOKEN}")]


def test_wire_get_with_a_bad_batch_id_is_422_and_never_touches_the_database():
    db = ScriptedDb(rules())
    r = client(api.ingestion_box(db, Limiter())).get("/api/v1/ingest/batches/not-a-uuid", headers=auth())
    assert r.status_code == 422 and r.json()["error"]["code"] == "SCHEMA_INVALID" and db.conns == []


def test_wire_router_maps_the_fake_the_same_way():
    ok = client(FakeIngest()).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert ok.status_code == 200 and ok.json()["status"] == "ACCEPTED"
    replay = client(FakeIngest(replay=True)).post("/api/v1/ingest/batches", json=payload(), headers=auth())
    assert replay.headers["idempotent-replay"] == "true"
    refused = client(FakeIngest(result={**FakeIngest().result, "status": "REJECTED"})).post(
        "/api/v1/ingest/batches", json=payload(), headers=auth())
    assert refused.status_code == 422
    assert seen(client(FakeIngest()).post("/api/v1/ingest/batches", json=payload())) == \
        golden("POST_api_v1_ingest_batches", "no-credentials")


# ---- legacy POST /events ----
EVENT = dict(asset_id=1, event_type="Hvac_Fault", ts=datetime(2025, 6, 1, 8, tzinfo=timezone.utc), severity="warning",
             details=None)


def event_rules(row, created):
    return [("FROM assets a LEFT JOIN event_types", row), ("uq_event_legacy_natural_key", {"partial_key": False}),
            ("INSERT INTO event_records", created)]


def test_create_event_stores_and_answers_as_before():
    db = ScriptedDb(event_rules({"asset_id": 1, "event_type_id": 4, "allowed": True}, {"event_id": 77}))
    assert api.ingestion_box(db, Limiter()).create_event(**EVENT) == {
        "id": 77, "asset_id": 1, "event_type": "hvac_fault", "ts": "2025-06-01T08:00:00Z", "severity": "warning"}
    assert db.conns[0].commits == 1
    assert "ON CONFLICT (asset_id, event_type_id, ts) DO NOTHING" in db.log[-1]


@pytest.mark.parametrize("row, created, error, text", [
    (None, None, api.EventInvalid, "Unknown asset_id 1."),
    ({"asset_id": 1, "event_type_id": None, "allowed": False}, None, api.EventInvalid, "Unknown event_type 'hvac_fault'."),
    ({"asset_id": 1, "event_type_id": 4, "allowed": False}, None, api.EventInvalid,
     "event_type 'hvac_fault' is not allowed for this asset's system."),
    ({"asset_id": 1, "event_type_id": 4, "allowed": True}, None, api.EventConflict,
     "This event already exists (same asset, event_type and ts)."),
])
def test_create_event_typed_errors_keep_the_old_messages(row, created, error, text):
    db = ScriptedDb(event_rules(row, created))
    with pytest.raises(error) as err:
        api.ingestion_box(db, Limiter()).create_event(**EVENT)
    assert err.value.message == text and db.conns[0].commits == 0


def test_create_event_database_down_is_typed_and_leaks_nothing(caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(api.EventUnavailable) as err:
        api.ingestion_box(FakeDb(down=True), Limiter()).create_event(**EVENT)
    assert err.value.message == "Database unavailable" and err.value.retryable and SECRET not in caplog.text


# ---- asset identity mapping ----
def test_asset_identity_resolves_over_a_caller_cursor_and_keeps_its_typed_errors():
    cur = Cursor([], [])
    with pytest.raises(api.IdentityNotFound):
        api.asset_identity(cur).resolve_asset(source_code="NOPE", external_id="E1")
    with pytest.raises(api.InvalidExternalId):
        api.asset_identity(cur).map_asset(source_code="NOPE", external_id=" ", asset_code="A")
    assert issubclass(api.IdentityConflict, ValueError) and api.parse_key_prefix(TOKEN) == "0123456789ab"
    assert api.parse_key_prefix("nope") is None and api.parse_key_prefix(None) is None
