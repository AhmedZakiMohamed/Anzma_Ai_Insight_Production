"""The ingest POST routes cap the raw body at 5 MiB while it is read, before any JSON parsing and before the source key is
looked up, whatever Content-Length says (absent, chunked, or lying). The OpenAPI document of both routes stays byte-identical."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import main  # noqa: E402
from app.api import ingestion_api  # noqa: E402
from fakes.ingestion import FakeIngest  # noqa: E402

CAP = 5 * 1024 * 1024
BATCH, SNAPSHOT = "/api/v1/ingest/batches", "/api/v1/ingest/inventory-snapshots"
AUTH = {"Authorization": "Bearer azk_0123456789ab_" + "A" * 40}
GOLDEN = Path(__file__).resolve().parent / "data" / "ingest_openapi_golden.json"
BATCH_BODY = {"contract_version": "1.0", "batch_id": "4f1c1f0e-3b0a-4a54-9f55-0d6a5f0a7c11", "sent_at": "2026-12-16T10:00:00Z",
              "source": {"source_code": "SRC-1", "connector": {"name": "c", "version": "1"}}, "building_code": "B", "records": []}


def make():
    fake = FakeIngest()
    app = FastAPI()
    app.include_router(ingestion_api.create_router(fake))
    app.exception_handler(RequestValidationError)(ingestion_api.request_validation_handler(fake))
    return fake, TestClient(app)


def chunks(total, size=65536):
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        sent += n
        yield b"x" * n


class BodyCap(unittest.TestCase):
    CODES = {BATCH: "BATCH_TOO_LARGE", SNAPSHOT: "SNAPSHOT_TOO_LARGE"}

    def refused(self, response, path, fake):
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json(), {"error": {"code": self.CODES[path], "message": "Request body exceeds 5 MiB.", "retryable": False}})
        self.assertEqual(fake.calls, [])                                     # no key lookup, no box call

    def test_declared_oversize_is_refused(self):
        for path in self.CODES:
            fake, client = make()
            self.refused(client.post(path, content=b"x" * (CAP + 1), headers=AUTH), path, fake)

    def test_oversize_without_content_length_is_refused_unparsed(self):
        for path in self.CODES:
            fake, client = make()
            response = client.post(path, content=chunks(CAP + 1), headers=AUTH)   # chunked: no Content-Length; not JSON, so a parse would be 422
            self.refused(response, path, fake)

    def test_oversize_with_a_lying_small_content_length_is_refused(self):
        for path in self.CODES:
            fake, client = make()
            response = client.post(path, content=b"x" * (CAP + 1), headers={**AUTH, "Content-Length": "10"})
            self.refused(response, path, fake)

    def test_oversize_without_a_key_is_refused_before_auth(self):
        fake, client = make()
        self.refused(client.post(SNAPSHOT, content=chunks(CAP + 1)), SNAPSHOT, fake)

    def test_the_stream_is_not_read_past_the_cap(self):
        fake, _ = make()
        app = FastAPI()
        app.include_router(ingestion_api.create_router(fake))
        pulled, sent = [], []

        async def receive():                                                 # an endless 64 KiB-per-message body, no Content-Length
            pulled.append(1)
            return {"type": "http.request", "body": b"x" * 65536, "more_body": True}

        async def send(message):
            sent.append(message)
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "path": SNAPSHOT, "raw_path": SNAPSHOT.encode(),
                 "query_string": b"", "root_path": "", "scheme": "http", "server": ("t", 80), "client": ("c", 1),
                 "headers": [(b"authorization", AUTH["Authorization"].encode())]}
        asyncio.run(app(scope, receive, send))
        self.assertEqual(sent[0]["status"], 413)
        self.assertLessEqual(len(pulled), CAP // 65536 + 1)

    def test_a_bad_content_length_is_400(self):
        for path in self.CODES:
            fake, client = make()
            response = client.post(path, content=b"{}", headers={**AUTH, "Content-Length": "abc"})
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (400, "INVALID_CONTENT_LENGTH"))

    def test_normal_bodies_still_pass(self):
        fake, client = make()
        self.assertEqual(client.post(BATCH, json=BATCH_BODY, headers=AUTH).status_code, 200)
        self.assertEqual(client.post(SNAPSHOT, json={"snapshot_id": "s1"}, headers=AUTH).status_code, 201)

    def test_a_body_at_exactly_the_cap_is_not_refused_for_size(self):
        fake, client = make()
        padding = "x" * (CAP - len(json.dumps({"snapshot_id": "s1", "p": ""})))
        body = json.dumps({"snapshot_id": "s1", "p": padding}).encode()
        self.assertEqual(len(body), CAP)
        self.assertEqual(client.post(SNAPSHOT, content=body, headers={**AUTH, "Content-Type": "application/json"}).status_code, 201)

    def test_auth_still_wins_over_a_malformed_body(self):
        fake, client = make()
        response = client.post(SNAPSHOT, content=b"not json", headers={"Content-Type": "application/json"})
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (401, "AUTH_MISSING"))
        response = client.post(BATCH, json={"batch_id": "x"}, headers=AUTH)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (422, "SCHEMA_INVALID"))

    def test_other_post_routes_are_not_capped_here(self):
        _, client = make()
        self.assertEqual(client.post("/events", content=b"x" * (CAP + 1)).status_code, 422)


def subset(spec):
    paths = {p: {"post": spec["paths"][p]["post"]} for p in (BATCH, SNAPSHOT)}
    schemas = json.loads(GOLDEN.read_text(encoding="utf-8"))["schemas"]
    return {"paths": paths, "schemas": {n: spec["components"]["schemas"][n] for n in schemas}}


class OpenApiUnchanged(unittest.TestCase):
    def test_both_routes_document_the_same_request_and_responses(self):
        expected = GOLDEN.read_text(encoding="utf-8")
        self.assertEqual(json.dumps(subset(main.api.openapi()), indent=1, sort_keys=True) + "\n", expected)


if __name__ == "__main__":
    unittest.main()
