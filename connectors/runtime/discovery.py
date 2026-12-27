"""One bounded, read-only walk of an instance's source system, answered as an ``inventory/1.2`` snapshot (1.3 when the adapter labels its nodes) (docs/RUNTIME_DEPLOYMENT.md section 8).

Only the adapter's ``discover_nodes`` and ``discover_points`` are called. Nothing is classified, written to disk or logged: the tree is sensitive
and every name in it is untrusted vendor text, so every error here is a fixed code and sentence (``DiscoveryError``), never vendor text.
Bounds: walk time, node and point counts, a pause between adapter calls, one walk per instance at a time, and a minimum gap measured from the END
of the instance's last walk (memory only: a restart clears it). Shortcut: the time limit is checked between adapter calls, so one call that never
returns is bounded only by the adapter's own timeout.
"""
from __future__ import annotations

import math
import threading
import time
import uuid
from datetime import datetime, timezone

from connectors.sdk import ErrorCategory, classify_exception
from connectors.sdk.capabilities import DISCOVERY_POINTS, DISCOVERY_RAW_TREE
from connectors.sdk.inventory import BlockingIssue
from connectors.sdk.inventory_v12 import InventorySnapshotV12
from connectors.sdk.inventory_v13 import InventorySnapshotV13, LabelledNode

MAX_NODES, MAX_POINTS = 50_000, 200_000      # Core's validator caps (app/boxes/ingestion/impl/inventory.py); Core's code is never imported here
REPLY_CAP_BYTES = 32 << 20
PAGE_LIMIT = 200
PAUSE_SECONDS = 0.1                          # at least this long between the walk's own adapter calls
MIN_GAP_SECONDS = 600                        # from the end of the last walk of the same instance; at least the walk limit when that is longer
MAX_FAILURES_IN_A_ROW = 3

_ERRORS = {
    "INSTANCE_NOT_READY": (409, "The instance is not running or cannot be read."),
    "INSTANCE_BUSY": (409, "The instance is busy with its own run."),
    "DISCOVERY_RUNNING": (409, "A walk of this instance is already in progress."),
    "DISCOVERY_TOO_LARGE": (413, "The source tree is larger than the allowed size."),
    "CAPABILITY_MISSING": (422, "The adapter does not support reading the source tree."),
    "DISCOVERY_TOO_SOON": (429, "A walk of this instance ended too recently; try again later."),
    "SOURCE_UNREACHABLE": (502, "The source system could not be reached."),
    "SOURCE_AUTH_FAILED": (502, "The source system refused the read-only account."),
    "SOURCE_ERROR": (502, "The source system could not be read."),
    "DISCOVERY_DISABLED": (503, "Discovery is not enabled on this runtime."),
    "DISCOVERY_TIMEOUT": (504, "The walk reached its time limit."),
}
_BY_CATEGORY = {ErrorCategory.CONNECTION: "SOURCE_UNREACHABLE", ErrorCategory.TIMEOUT: "SOURCE_UNREACHABLE",
                ErrorCategory.RATE_LIMITED: "SOURCE_UNREACHABLE", ErrorCategory.AUTHENTICATION: "SOURCE_AUTH_FAILED",
                ErrorCategory.AUTHORIZATION: "SOURCE_AUTH_FAILED", ErrorCategory.UNSUPPORTED_CAPABILITY: "CAPABILITY_MISSING"}


class DiscoveryError(Exception):
    """A walk that ends in a fixed code. ``status`` and ``message`` come from the table above; ``retry_after`` only for 429."""

    def __init__(self, code: str, retry_after: int = 0):
        super().__init__(code)
        self.code, self.retry_after = code, retry_after
        self.status, self.message = _ERRORS[code]


class Discoverer:
    def __init__(self, walk_seconds: float = 600.0, *, clock=time.monotonic, sleep=time.sleep):
        self._walk_seconds, self._clock, self._sleep = walk_seconds, clock, sleep
        self._gap = max(MIN_GAP_SECONDS, walk_seconds)
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._ended: dict[str, float] = {}

    def discover(self, instance) -> dict:
        """The snapshot mapping for one instance, or ``DiscoveryError``. ``instance`` is a lifecycle ``Instance``."""
        registration, config = instance.registration, instance.config
        if DISCOVERY_RAW_TREE not in registration.descriptor.capability_names:
            raise DiscoveryError("CAPABILITY_MISSING")
        if not config.source_code:
            raise DiscoveryError("INSTANCE_NOT_READY")
        with self._lock:
            if self._running:                  # ONE walk at a time across the whole runtime (one customer network, one thread)
                raise DiscoveryError("DISCOVERY_RUNNING")
            ended = self._ended.get(config.instance_id)
            wait = self._gap - (self._clock() - ended) if ended is not None else 0
            if wait > 0:
                raise DiscoveryError("DISCOVERY_TOO_SOON", math.ceil(wait))
            self._running.add(config.instance_id)
        try:
            with instance.discovering() as (connector, stopped):
                try:
                    return self._walk(registration, config, connector, stopped)
                except DiscoveryError:
                    raise
                except Exception:      # noqa: BLE001 - an adapter that breaks its contract: a fixed code, never its text
                    raise DiscoveryError("SOURCE_ERROR") from None
                finally:
                    with self._lock:
                        self._ended[config.instance_id] = self._clock()
        finally:
            with self._lock:
                self._running.discard(config.instance_id)

    def _walk(self, registration, config, connector, stopped) -> dict:
        capabilities = registration.descriptor.capability_names
        start, last_call = self._clock(), None
        failed = streak = incomplete_pages = 0

        def attempt(method, *args, **kwargs):
            """One paced adapter call. None = a listing failure, counted; auth failure or three in a row ends the walk."""
            nonlocal last_call, failed, streak
            if stopped():
                raise DiscoveryError("INSTANCE_NOT_READY")
            if last_call is not None and self._clock() - last_call < PAUSE_SECONDS:
                self._sleep(PAUSE_SECONDS - (self._clock() - last_call))
            if self._clock() - start >= self._walk_seconds:
                raise DiscoveryError("DISCOVERY_TIMEOUT")
            try:
                page = method(*args, **kwargs)
            except Exception as exc:      # noqa: BLE001 - classified; the text is never kept
                code = _BY_CATEGORY.get(classify_exception(exc), "SOURCE_ERROR")
                failed, streak = failed + 1, streak + 1
                if code == "SOURCE_AUTH_FAILED" or streak >= MAX_FAILURES_IN_A_ROW:
                    raise DiscoveryError(code) from None
                return None
            finally:
                last_call = self._clock()
            streak = 0
            return page

        nodes, cursor = [], None
        while True:
            page = attempt(connector.discover_nodes, cursor=cursor, limit=PAGE_LIMIT)
            if page is None:
                continue                       # the same cursor again: a failure never skips a page
            nodes.extend(page.items)
            if len(nodes) > MAX_NODES:
                raise DiscoveryError("DISCOVERY_TOO_LARGE")
            incomplete_pages += not page.complete
            cursor = page.next_cursor
            if cursor is None:
                break
        holders = [n for n in nodes if n.holds_points]
        points = []
        if DISCOVERY_POINTS in capabilities:
            for node in holders:
                cursor = None
                while True:
                    page = attempt(connector.discover_points, node.external_id, cursor=cursor, limit=PAGE_LIMIT)
                    if page is None:
                        break                  # this node's list is cut short: counted, the snapshot says so
                    points.extend(page.items)
                    if len(points) > MAX_POINTS:
                        raise DiscoveryError("DISCOVERY_TOO_LARGE")
                    incomplete_pages += not page.complete
                    cursor = page.next_cursor
                    if cursor is None:
                        break
        issues = [BlockingIssue("incomplete_reason", code, count) for code, count in (
            ("listing_failed", failed), ("source_incomplete", incomplete_pages),
            ("points_not_listed", len(holders) if DISCOVERY_POINTS not in capabilities else 0)) if count]
        complete = not issues
        labelled = sum(isinstance(n, LabelledNode) for n in nodes)
        if labelled and labelled != len(nodes):      # an adapter labels every node or none ("other" when it does not know)
            raise DiscoveryError("SOURCE_ERROR")
        return (InventorySnapshotV13 if labelled else InventorySnapshotV12).build(
            snapshot_id=str(uuid.uuid4()), source_code=config.source_code, connector_id=registration.adapter_id,
            connector_version=registration.descriptor.adapter_version, generated_at=datetime.now(timezone.utc).isoformat(),
            complete=complete, evidence_origin="lab_restored_backup" if config.simulator or registration.synthetic else "live_customer_site",
            scope="local_server", local_coverage="complete" if complete else "incomplete", site_coverage="not_assessed",
            blocking_issues=tuple(issues), assets=tuple(nodes), points=tuple(points)).to_mapping()
