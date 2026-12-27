"""EBO EWS connector, phase 1: lifecycle and read-only asset/point discovery.

Implements ConnectorLifecycle and AssetDiscoveryConnector from the SDK, plus the raw tree (discovery.raw_tree, declared in
descriptor.json only). The manifest declares only what exists here.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from connectors.sdk import (ConnectionTest, ConnectorFailure, ConnectorHealth, ConnectorManifest, ErrorCategory,
                            ExternalAsset, ExternalNode, ExternalPoint, Page, load_manifest)

from .client import AuthenticationFailed, EwsClient, EwsError, EwsTimeout, ZeepEwsClient
from .config import EboConfig
from .discovery import DiscoveryError, DiscoveryReport, Discoverer
from .live import ValuesRead, read_history, read_values

log = logging.getLogger("anzma.connectors.ebo_ews")

MANIFEST = load_manifest(Path(__file__).with_name("manifest.json"))
MAX_LIMIT = 1000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class EboEwsConnector:
    manifest: ConnectorManifest = MANIFEST

    def __init__(self, config: EboConfig, client: EwsClient | None = None, *, sleep=time.sleep):
        self._config = config
        self._client: EwsClient = client or ZeepEwsClient(config)
        self._discoverer = Discoverer(self._client, config, sleep=sleep)
        self._sleep = sleep
        self._tripped = False  # auth circuit breaker: stays open until a new connector is built from new configuration
        self._last_ok: str | None = None
        self._last_error: tuple[str, str] | None = None  # (checked_at, error_code)

    def __repr__(self) -> str:
        return "EboEwsConnector(...)"

    @property
    def tripped(self) -> bool:
        return self._tripped

    def set_diagnostics(self, recorder) -> None:
        """Attach an opt-in passive recorder (diagnostics.py). It sends nothing and changes no counts."""
        self._discoverer.diagnostics = recorder

    @property
    def report(self) -> DiscoveryReport:
        return self._discoverer.report

    # -- lifecycle -------------------------------------------------------------------
    def test_connection(self) -> ConnectionTest:
        started, checked_at = time.monotonic(), _now()
        caps = self.manifest.capabilities
        if self._tripped:  # no SOAP call at all
            return ConnectionTest(False, checked_at, caps, None, "AUTHENTICATION_FAILED",
                                  "Authentication failed earlier; reconfigure the credentials before retrying.")
        try:
            self._client.get_web_service_information()
        except AuthenticationFailed:
            self._tripped = True
            code, message = "AUTHENTICATION_FAILED", "The server rejected the credentials."
        except EwsTimeout:
            code, message = "TIMEOUT", "The server did not answer in time."
        except EwsError:
            code, message = "CONNECTION_FAILED", "The server could not be reached or did not answer as expected."
        else:
            self._last_ok = checked_at
            return ConnectionTest(True, checked_at, caps, int((time.monotonic() - started) * 1000))
        self._last_error = (checked_at, code)
        return ConnectionTest(False, checked_at, caps, int((time.monotonic() - started) * 1000), code, message)

    def health(self) -> ConnectorHealth:
        result = self.test_connection()
        if not result.ok:
            return ConnectorHealth("DISCONNECTED", result.checked_at, self._last_ok, result.checked_at,
                                   result.error_code, result.message, result.latency_ms)
        report = self.report
        if not report.complete:
            return ConnectorHealth("DEGRADED", result.checked_at, result.checked_at, None, "DISCOVERY_INCOMPLETE",
                                   "Last discovery was incomplete: " + report.reasons_text(), result.latency_ms)
        return ConnectorHealth("CONNECTED", result.checked_at, result.checked_at, None, None, None, result.latency_ms)

    # -- discovery -------------------------------------------------------------------
    def _guard(self, limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise DiscoveryError(f"limit must be between 1 and {MAX_LIMIT}")
        if self._tripped:
            raise AuthenticationFailed("authentication previously failed; reconfigure before retrying")

    def _run(self, fn, *args):
        try:
            return fn(*args)
        except AuthenticationFailed:
            self._tripped = True
            raise

    def discover_assets(self, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalAsset]:
        self._guard(limit)
        items, next_cursor, complete = self._run(self._discoverer.discover_assets, cursor, limit)
        log.info("discover_assets: %d assets, complete=%s, reasons=%s", len(items), complete, self.report.reasons_text())
        return Page(items, next_cursor, complete)

    def discover_nodes(self, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalNode]:
        """The raw tree (inventory/1.2), one page of listed containers at a time. EBO nodes carry no labels."""
        self._guard(limit)
        items, next_cursor, complete = self._run(self._discoverer.discover_nodes, cursor, limit)
        log.info("discover_nodes: %d nodes, complete=%s, reasons=%s", len(items), complete, self.report.reasons_text())
        return Page(items, next_cursor, complete)

    def raw_nodes(self) -> tuple[ExternalNode, ...]:
        """The raw tree of the walk so far (inventory/1.2): every listed container with EBO's own type, folders included.
        The ``discover_assets`` result is unchanged; this is the same walk seen without the value-holder filter."""
        return tuple(self._discoverer.raw_nodes)

    def discover_points(self, asset_external_id: str, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalPoint]:
        self._guard(limit)
        items, next_cursor, complete = self._run(self._discoverer.discover_points, asset_external_id, cursor, limit)
        log.info("discover_points: %d points, complete=%s", len(items), complete)
        return Page(items, next_cursor, complete)

    # -- scheduled current-value read (used only by the sync job; needs a client enabled for GetValues) --------------
    def read_values(self, ids, *, cancelled=lambda: False) -> ValuesRead:
        """Read the given point ids with ``GetValues`` (read-only). Returns readings and counted problems; raises a classified failure when
        EBO could not be reached at all. A time or quality EBO did not supply stays absent: nothing is added here."""
        if self._tripped:
            raise ConnectorFailure(ErrorCategory.AUTHENTICATION, "authentication failed earlier; reconfigure the credentials")
        try:
            return read_values(self._client, ids, request_delay=self._config.request_delay, sleep=self._sleep, cancelled=cancelled)
        except ConnectorFailure as exc:
            if exc.category is ErrorCategory.AUTHENTICATION:
                self._tripped = True
            raise

    def read_history(self, request, *, cancelled=lambda: False):
        """One read-only ``GetHistory`` request; returns EBO's raw reply (or None if cancelled first). Nothing is parsed, defaulted or paired here."""
        if self._tripped:
            raise ConnectorFailure(ErrorCategory.AUTHENTICATION, "authentication failed earlier; reconfigure the credentials")
        try:
            return read_history(self._client, request, cancelled=cancelled)
        except ConnectorFailure as exc:
            if exc.category is ErrorCategory.AUTHENTICATION:
                self._tripped = True
            raise

