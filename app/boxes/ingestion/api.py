"""Public contract of the Ingestion + Source Registry box (docs/BLACK_BOX_ARCHITECTURE.md section 2.5). The only module
other code may import.

Moved, not redesigned: the ingest 1.0 wire contract (``POST /api/v1/ingest/batches``, ``GET /api/v1/ingest/batches/{id}``)
is unchanged. The whole request flow (schema check, source authentication, rate limit, batch processing) runs on ONE
connection with the same commit points as before, so it is one method, ``ingest_batch``. The Source Registry exposes only
what exists: ``data_sources`` and the ingestion credentials (migrations 006-008), read inside ``ingest_batch`` /
``get_batch``. ``asset_identity(cursor)`` gives the asset identity mapping over a caller-owned cursor
(``scripts/ingestion_admin.py``). Typed errors are in ``errors.py`` and re-exported here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.boxes.db.api import ConnectionProvider
from app.boxes.ingestion.errors import (EventConflict, EventError, EventInvalid, EventUnavailable,  # noqa: F401  (re-exported)
                                        IdentityConflict, IdentityNotFound, IngestionError, InvalidExternalId,
                                        RecordRejected)
from app.boxes.ingestion.types import (AssetIdentity, BuildingIdentity, ExternalAssetMapping,  # noqa: F401  (re-exported)
                                       IdentityMappings, IdentityStore, MapItemResult, MapManyResult, MappingResult,
                                       MapRequest, SourceIdentity, parse_key_prefix)

CONTRACT_VERSION = "1.2.0"   # 1.2.0: submit_inventory_snapshot / inventory_state (inventory/1.1, T2; MINOR, additive; ingest 1.0 unchanged)


@dataclass(frozen=True)
class BatchOutcome:
    result: dict[str, Any]      # the ingest 1.0 response body (HTTP 422 when result["status"] == "REJECTED", else 200)
    replay: bool                # True: the same batch_id and payload was already stored (Idempotent-Replay header)


@dataclass(frozen=True)
class InventoryOutcome:
    result: dict[str, Any]      # snapshot_id, content_hash, scope, evidence_origin, complete, coverage, authority, reason
    replay: bool                # True: the same snapshot_id and content_hash was already stored


class AdmissionLimiter(Protocol):
    def retry_after(self, key: str) -> int | None:
        """None = admitted; otherwise the seconds to wait. Consumes a token when it admits."""


class IngestAPI(Protocol):
    def ingest_batch(self, authorization: str | None, body: dict[str, Any], *, batch_id: str) -> BatchOutcome:
        """Authenticate the source key (``Authorization: Bearer azk_...``), admit it through the rate limiter, process
        the batch. Raises IngestionError (``status``/``code``/``retryable``; 429 carries ``retry_after``; 503
        INGESTION_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE) for every rejection."""

    def authenticate_key(self, authorization: str | None) -> None:
        """Check the source key only (one connection, nothing written, no rate-limit token used). Returns None for a
        valid key; raises the same IngestionError as ``ingest_batch`` for a missing / invalid (401) or disabled (403)
        key, 503 SERVICE_UNAVAILABLE / INGESTION_SCHEMA_NOT_APPLIED (no batch_id). The edge calls it before it reveals
        schema (422) details, so only an authenticated source learns field names."""

    def get_batch(self, authorization: str | None, batch_id: str) -> dict[str, Any]:
        """The recorded outcome of this source's batch with the full rejection payloads. Raises IngestionError
        (422 not a UUID, 404 BATCH_NOT_FOUND, auth and 503 as above)."""

    def submit_inventory_snapshot(self, authorization: str | None, body: dict[str, Any]) -> InventoryOutcome:
        """Store one ``inventory/1.1`` snapshot immutably for the authenticated source (credential scope
        ``ingest:inventory``). Validation, hashing and promotion are deterministic code. The snapshot is ``observed``
        unless it is complete for local_server scope and newer than the current authoritative one; an incomplete snapshot
        never replaces authoritative inventory and never touches assets, mappings or discovered assets. Raises
        IngestionError (401/403 auth, 422 InventoryRejected code, 409 SNAPSHOT_ID_REUSED, 429, 503)."""

    def inventory_state(self, authorization: str | None) -> dict[str, Any]:
        """Per evidence origin: the newest snapshot (coverage, issues as counts) and the authoritative local-server
        snapshot, for the authenticated source. Counts and coverage only; lab and live are never merged."""

    def create_event(self, *, asset_id: int, event_type: str, ts: datetime, severity: str,
                     details: dict[str, Any] | None) -> dict[str, Any]:
        """Legacy ``POST /events``: store one event. Raises EventInvalid / EventConflict / EventUnavailable."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "ingestion", "status", "contract_version", "checks"}."""


def ingestion_box(db: ConnectionProvider, limiter: AdmissionLimiter) -> IngestAPI:
    """The real implementation over the operational connections and the per-source ingestion rate limiter."""
    from app.boxes.ingestion.impl.box import IngestionImpl   # lazy: impl imports api.py
    return IngestionImpl(db, limiter, CONTRACT_VERSION)


def asset_identity(cursor: Any) -> IdentityMappings:
    """Asset identity mapping (map_asset / map_door / resolve_asset / resolve_door / map_many) over a caller-owned
    dict-row cursor; the caller owns the transaction."""
    from app.boxes.ingestion.impl.identity_pg import IdentityPostgresStore
    return IdentityMappings(IdentityPostgresStore(cursor))
