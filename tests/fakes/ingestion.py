"""Fake Ingestion box (IngestAPI) for tests of routers and other boxes and for the contract test: no database, no limiter."""
from __future__ import annotations

from app.boxes.ingestion.api import BatchOutcome, IngestionError, InventoryOutcome, ManifestOutcome

CONTRACT_VERSION = "1.3.0"
BATCH = {"batch_id": "4f1c1f0e-3b0a-4a54-9f55-0d6a5f0a7c11", "status": "ACCEPTED", "contract_version": "1.0",
         "counts": {"received": 0, "accepted": 0, "duplicate": 0, "rejected": 0}, "results": [], "rejected": [],
         "rejected_truncated": False, "warnings": [], "transaction": "COMMITTED"}


class FakeIngest:
    """Records every call. Like the real box it rejects a missing key with AUTH_MISSING (401); ``fail_with`` (an
    IngestionError or EventError) is raised instead of answering; ``replay=True`` answers as a stored replay;
    ``down=True`` makes health() report down."""

    def __init__(self, result: dict | None = None, *, replay: bool = False, fail_with: Exception | None = None,
                 down: bool = False):
        self.result, self.replay, self.fail_with, self.down, self.calls = result or dict(BATCH), replay, fail_with, down, []

    def _check(self, authorization):
        if self.fail_with is not None:
            raise self.fail_with
        if authorization is None or not authorization.strip():
            raise IngestionError(401, "AUTH_MISSING", "A source API key is required.")

    def ingest_batch(self, authorization, body, *, batch_id) -> BatchOutcome:
        self.calls.append(("ingest_batch", authorization, body, batch_id))
        self._check(authorization)
        return BatchOutcome(self.result, self.replay)

    def authenticate_key(self, authorization) -> None:
        self.calls.append(("authenticate_key", authorization))
        self._check(authorization)

    def get_batch(self, authorization, batch_id) -> dict:
        self.calls.append(("get_batch", authorization, batch_id))
        self._check(authorization)
        return self.result

    def submit_inventory_snapshot(self, authorization, body) -> InventoryOutcome:
        self.calls.append(("submit_inventory_snapshot", authorization, body))
        self._check(authorization)
        return InventoryOutcome({"snapshot_id": body.get("snapshot_id"), "authority": "observed"}, self.replay)

    def inventory_state(self, authorization) -> dict:
        self.calls.append(("inventory_state", authorization))
        self._check(authorization)
        return {"source_code": "fake", "origins": {}}

    def register_manifest(self, authorization, body) -> ManifestOutcome:
        self.calls.append(("register_manifest", authorization, body))
        self._check(authorization)
        return ManifestOutcome({"id": body.get("id"), "version": body.get("version")}, self.replay)

    def list_manifests(self) -> list:
        self.calls.append(("list_manifests",))
        if self.fail_with is not None:
            raise self.fail_with
        return []

    def get_manifest(self, adapter_id, version=None) -> dict:
        self.calls.append(("get_manifest", adapter_id, version))
        if self.fail_with is not None:
            raise self.fail_with
        return {"id": adapter_id, "version": version or "0.1.0", "capabilities": ["history.events"]}

    def source_status(self, *, building_ids, source_code=None) -> list:
        self.calls.append(("source_status", building_ids, source_code))
        if self.fail_with is not None:
            raise self.fail_with
        return []

    def mapping_review(self, source_code, *, building_ids, evidence_origin="live_customer_site", status="all", limit=100,
                       offset=0) -> dict:
        self.calls.append(("mapping_review", source_code, building_ids, evidence_origin, status, limit, offset))
        if self.fail_with is not None:
            raise self.fail_with
        return {"source_code": source_code, "items": []}

    def create_event(self, *, asset_id, event_type, ts, severity, details) -> dict:
        self.calls.append(("create_event", asset_id, event_type, ts, severity, details))
        if self.fail_with is not None:
            raise self.fail_with
        return {"id": 1, "asset_id": asset_id, "event_type": event_type.lower(),
                "ts": ts.isoformat().replace("+00:00", "Z"), "severity": severity}

    def health(self) -> dict:
        return {"box": "ingestion", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "schema", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
