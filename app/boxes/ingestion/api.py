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
from typing import Any, Collection, Protocol, Sequence

from app.boxes.db.api import ConnectionProvider
from app.boxes.ingestion.errors import (EventConflict, EventError, EventInvalid, EventUnavailable,  # noqa: F401  (re-exported)
                                        IdentityConflict, IdentityNotFound, IngestionError, InvalidExternalId,
                                        RecordRejected)
from app.boxes.ingestion.types import (AssetIdentity, BuildingIdentity, ExternalAssetMapping,  # noqa: F401  (re-exported)
                                       IdentityMappings, IdentityStore, MapItemResult, MapManyResult, MappingResult,
                                       MapRequest, SourceIdentity, parse_key_prefix)

CONTRACT_VERSION = "1.9.0"   # 1.9.0: guided BMS connections (connection_profiles / list / get / create / update / delete_connection, prepare and record a connection test; MINOR, additive). 1.8.0: AssetSync.replay_unresolved (records refused as ASSET_UNRESOLVED, replayed once their id is linked; migration 035; in-process only; MINOR, additive). 1.7.0: asset_sync / AssetSync (assets and links from discovered devices, migration 034; in-process only, not on IngestAPI; MINOR, additive; called by Discovery when the install switch is on). 1.6.0: submit_inventory_snapshot and the trusted store also accept inventory/1.3 (connector labels; migration 031; MINOR, additive: 1.1, 1.2 and every signature unchanged). 1.5.0: trusted_inventory_store / TrustedInventoryStore (in-process inventory store for Discovery, no key, not on IngestAPI; MINOR, additive; no route, ingest 1.0, inventory/1.1, inventory/1.2 or existing signature changes). 1.4.0: submit_inventory_snapshot also accepts inventory/1.2 (raw tree, asset holds_points; migration 028; MINOR, additive; ingest 1.0, inventory/1.1 and every method signature unchanged). 1.3.0: register_manifest / list_manifests / get_manifest / source_status / mapping_review / register_manifest_on (connector manifest registry and read-only status, migration 026, G2; MINOR, additive; ingest 1.0 and inventory/1.1 unchanged). 1.2.0: submit_inventory_snapshot / inventory_state (inventory/1.1, T2; MINOR, additive; ingest 1.0 unchanged)


@dataclass(frozen=True)
class BatchOutcome:
    result: dict[str, Any]      # the ingest 1.0 response body (HTTP 422 when result["status"] == "REJECTED", else 200)
    replay: bool                # True: the same batch_id and payload was already stored (Idempotent-Replay header)


@dataclass(frozen=True)
class InventoryOutcome:
    result: dict[str, Any]      # snapshot_id, content_hash, scope, evidence_origin, complete, coverage, authority, reason
    replay: bool                # True: the same snapshot_id and content_hash was already stored


@dataclass(frozen=True)
class ManifestOutcome:
    manifest: dict[str, Any]    # the validated connector-manifest/1.0 document plus registered_at
    replay: bool                # True: the same (id, version) was already registered with the same content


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
        """Store one ``inventory/1.1``, ``1.2`` (raw tree) or ``1.3`` (labelled raw tree) snapshot immutably for the authenticated source (credential scope
        ``ingest:inventory``). Validation, hashing and promotion are deterministic code. The snapshot is ``observed``
        unless it is complete for local_server scope and newer than the current authoritative one; an incomplete snapshot
        never replaces authoritative inventory and never touches assets, mappings or discovered assets. Raises
        IngestionError (401/403 auth, 422 InventoryRejected code, 409 SNAPSHOT_ID_REUSED, 429, 503)."""

    def inventory_state(self, authorization: str | None) -> dict[str, Any]:
        """Per evidence origin: the newest snapshot (coverage, issues as counts) and the authoritative local-server
        snapshot, for the authenticated source. Counts and coverage only; lab and live are never merged."""

    def register_manifest(self, authorization: str | None, body: dict[str, Any]) -> ManifestOutcome:
        """Store one ``connector-manifest/1.0`` document for the authenticated source (credential scope ``ingest:manifest``). A
        registered (id, version) is never overwritten: the same content is a replay, different content is 409
        MANIFEST_VERSION_CONFLICT. Raises IngestionError (401/403 auth, 422 MANIFEST_INVALID, 429, 503)."""

    def list_manifests(self) -> list[dict[str, Any]]:
        """Every registered manifest, ordered by adapter id and version. The caller authorizes; no building data."""

    def get_manifest(self, adapter_id: str, version: str | None = None) -> dict[str, Any]:
        """One manifest (the most recently registered version when ``version`` is None). Raises IngestionError 404
        MANIFEST_NOT_REGISTERED, 503 MANIFEST_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE. Core never reads connector files."""

    def source_status(self, *, building_ids: Collection[int] | None, source_code: str | None = None) -> list[dict[str, Any]]:
        """Read-only status per source inside ``building_ids`` (None = every building, empty = none; at most 200 sources):
        adapter, enabled, last success, last error CATEGORY (never the text), stored liveness, and per evidence origin the newest
        inventory snapshot with mapped / unmapped asset and point counts. No secret or credential data. Raises IngestionError
        (503 CONNECTOR_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE)."""

    def mapping_review(self, source_code: str, *, building_ids: Collection[int] | None, evidence_origin: str = "live_customer_site",
                       status: str = "all", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Read-only list of the newest snapshot's points of one source with the Core device each resolves to, or None when
        unmapped (``status`` all | mapped | unmapped; limit 1-500). Raises IngestionError (404 SOURCE_NOT_FOUND for an unknown OR
        out-of-scope source, 422 EVIDENCE_ORIGIN_INVALID / STATUS_INVALID / PAGINATION_INVALID, 503)."""

    # ---- saved BMS connections (connection phase only; no discovery, classification or mapping) -------------------------------
    def connection_profiles(self) -> list[dict[str, Any]]:
        """The implemented connection profiles (fields, limits, auth methods, fixed values): the single catalogue the wizard renders."""

    def list_connections(self, *, building_ids: Collection[int] | None) -> list[dict[str, Any]]:
        """Saved connections in the building scope (None = all), each with status, last test and whether a test may run now. No secret."""

    def get_connection(self, connection_id: str, *, building_ids: Collection[int] | None) -> dict[str, Any]:
        """One connection with its last test and recent test history. Raises IngestionError (404 CONNECTION_NOT_FOUND, 503)."""

    def create_connection(self, body: dict[str, Any], *, building_id: int | None, actor: dict[str, Any]) -> dict[str, Any]:
        """Validate and save (credentials encrypted). Raises IngestionError (422 CONNECTION_INVALID with ``field_errors`` / PROFILE_UNKNOWN,
        503 SECRET_STORAGE_NOT_CONFIGURED / CONNECTIONS_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE)."""

    def update_connection(self, connection_id: str, body: dict[str, Any], *, building_id: int | None,
                          building_ids: Collection[int] | None, actor: dict[str, Any]) -> dict[str, Any]:
        """Change a connection; a blank credential keeps the saved one. Raises as create, plus 404 and 409 CONNECTION_CHANGED."""

    def delete_connection(self, connection_id: str, *, building_ids: Collection[int] | None, actor: dict[str, Any]) -> None:
        """Delete a connection, its credentials and its test history. Raises IngestionError (404, 503)."""

    def prepare_connection_test(self, connection_id: str, *, building_ids: Collection[int] | None) -> dict[str, Any]:
        """Retry guard + test slot claim + the settings and in-memory credential for the connector runtime. Raises IngestionError
        (404, 409 AUTH_RETRY_BLOCKED, 429 TEST_TOO_SOON, 503 SECRET_UNREADABLE / SECRET_STORAGE_NOT_CONFIGURED)."""

    def record_connection_test(self, connection_id: str, prepared: dict[str, Any], result: dict[str, Any], *, actor: dict[str, Any]) -> dict[str, Any]:
        """Classify the runtime's result document, store it and the new status, and return the connection."""

    def record_connection_test_unavailable(self, connection_id: str, *, actor: dict[str, Any], code: str) -> None:
        """Audit a test that could not reach the runtime (no status change)."""

    def create_event(self, *, asset_id: int, event_type: str, ts: datetime, severity: str,
                     details: dict[str, Any] | None) -> dict[str, Any]:
        """Legacy ``POST /events``: store one event. Raises EventInvalid / EventConflict / EventUnavailable."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "ingestion", "status", "contract_version", "checks"}."""


def ingestion_box(db: ConnectionProvider, limiter: AdmissionLimiter) -> IngestAPI:
    """The real implementation over the operational connections and the per-source ingestion rate limiter."""
    from app.boxes.ingestion.impl.box import IngestionImpl   # lazy: impl imports api.py
    return IngestionImpl(db, limiter, CONTRACT_VERSION)


class TrustedInventoryStore(Protocol):
    """Inventory store for trusted in-process callers (Discovery). Deliberately NOT part of ``IngestAPI``: only the Container builds it."""

    def store(self, source_code: str, body: dict[str, Any]) -> InventoryOutcome:
        """Same validator (``validate_snapshot``) and write path as ``submit_inventory_snapshot``, with no source key, scope or rate
        limit. The source must exist and be enabled. Raises IngestionError (404 SOURCE_NOT_FOUND, 403 SOURCE_DISABLED, 422 inventory
        codes, 409 SNAPSHOT_ID_REUSED, 503)."""


def trusted_inventory_store(db: ConnectionProvider) -> TrustedInventoryStore:
    from app.boxes.ingestion.impl.box import TrustedInventoryImpl   # lazy: impl imports api.py
    return TrustedInventoryImpl(db)


class AssetSync(Protocol):
    """Creates Core assets from discovered devices, for trusted in-process callers. Deliberately NOT part of ``IngestAPI``."""

    def sync_assets(self, source_code: str, devices: Sequence[dict[str, Any]], *, test_data: bool,
                    user_id: int | None = None) -> dict[str, Any]:
        """One transaction. Each device: external_id, name (or None: the external_id is used), asset_type (the source's text),
        category (a system code), building (client number or None), floor (int, 0 or more), room (name or None). Text must be
        printable. ``test_data`` must match a stored discovery run of the source. A new device gets a location
        ``B<building> / F<floor> / <room>`` in the source's building, an asset ``D<source_id>-<hash>`` and a permanent link with
        origin ``discovery`` (``discovery_test`` when ``test_data``). A link made by hand is left alone; a discovery link gets its
        name and location updated, never its category. One audit row when something changed.

        Returns {source_code, devices: [{external_id, outcome, reason}], counts: {created, renamed, moved, unchanged, linked_by_hand,
        category_changed, refused}}. outcome/reason: created, updated, unchanged (reason None or category_changed), skipped
        (linked_by_hand), refused (invalid_input, duplicate_external_id, asset_code_exists, location_name_used). The whole call is refused with
        IngestionError: 404 SOURCE_NOT_FOUND, 403 SOURCE_DISABLED, 409 LIVE_DATA_PRESENT (test data while any live discovery run or
        discovery link exists) / TEST_DATA_PRESENT (live data while any discovery_test link exists) / NO_MATCHING_RUN /
        ASSET_SYNC_CONFLICT (retryable), 422 SOURCE_CODE_INVALID / TEST_DATA_INVALID / USER_ID_INVALID / TOO_MANY_DEVICES,
        503 ASSET_SYNC_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE (retryable, also a lock not obtained in 5 seconds)."""

    def replay_unresolved(self, source_code: str, *, accept_test_data: bool) -> dict[str, Any]:
        """One transaction. This source's records refused as ASSET_UNRESOLVED whose external id is now linked in its building run
        through the normal ingestion checks, as a new batch (connector ``anzma.core-replay``, BACKFILL) of the same source; the
        back-date and future limits and the fact's received_at use each record's first receipt. A record that fails now is kept in
        ingestion_rejections with its new reason. Each refused record is replayed once; at most 5000 distinct records per call.
        Record kinds no working key of the source may ingest wait. The source's health columns are not changed. A source with a
        test-data discovery run is replayed only when ``accept_test_data`` and no live discovery run or link exists (else all zero).
        Records Core's replay refused are never replayed again.

        Returns {source_code, accepted, duplicate, rejected}. IngestionError: 404 SOURCE_NOT_FOUND, 403 SOURCE_DISABLED,
        409 REPLAY_CONFLICT (retryable), 503 REPLAY_SCHEMA_NOT_APPLIED / SERVICE_UNAVAILABLE (retryable)."""


def asset_sync(db: ConnectionProvider) -> AssetSync:
    from app.boxes.ingestion.impl.box import AssetSyncImpl   # lazy: impl imports api.py
    return AssetSyncImpl(db)


def register_manifest_on(cursor: Any, body: dict[str, Any]) -> ManifestOutcome:
    """Provisioning entry (``scripts/register_connector_manifests.py``): validate and store one manifest on a caller-owned
    dict-row cursor, with no source key. The caller owns the transaction. Raises IngestionError (422 / 409)."""
    from app.boxes.ingestion.impl import manifests
    row, replay = manifests.register(cursor, body, None)
    return ManifestOutcome(manifests.view(row), replay)


def asset_identity(cursor: Any) -> IdentityMappings:
    """Asset identity mapping (map_asset / map_door / resolve_asset / resolve_door / map_many) over a caller-owned
    dict-row cursor; the caller owns the transaction."""
    from app.boxes.ingestion.impl.identity_pg import IdentityPostgresStore
    return IdentityMappings(IdentityPostgresStore(cursor))
