"""Discovery attempts (private): ``discover_now``, the retry rules, the state and the due selection. State lives in memory only (owner
decision: no attempts table); after a Core restart a source with a run is ``unverified`` (O5: no refresh walk at start). Design:
docs/plans/specs/discovery/discovery-box-design.md sections 7 to 9."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.boxes.discovery.errors import DiscoveryError, GatewayError
from app.boxes.discovery.impl.trusted import store_checked
from app.boxes.discovery.types import DiscoveryRun, DiscoveryState

logger = logging.getLogger("anzma.discovery")
RETRY_WAIT = timedelta(minutes=5)        # one fixed wait, repeated
RETRY_CAP = timedelta(seconds=900)       # a 429 Retry-After never waits longer
INCOMPLETE_WAIT = timedelta(hours=1)     # O8: an incomplete tree is retried once after this
SAME_FAILURES_LIMIT = 3                  # O7: TIMEOUT / SOURCE_ERROR stop after this many in a row
LIMITED = ("TIMEOUT", "SOURCE_ERROR")
NOISY = ("TLS_FAILED", "BAD_RESPONSE")   # repeated: WARN with the fixed code only


@dataclass
class _Entry:
    code: str | None = None              # last failure code; None after a success
    attempts: int = 0
    stop: bool = False                   # stop-class or limit reached: not due until an explicit discover_now
    last_at: datetime | None = None
    next_at: datetime | None = None
    ok_at: datetime | None = None        # a success in THIS process
    run_id: int | None = None
    good_at: datetime | None = None
    incomplete: bool = False             # the last success listed an incomplete tree
    retried: bool = False                # the one O8 retry was used
    held: Any = None                     # fetched snapshot kept when the store failed (memory only)
    class_code: str | None = None        # fixed code of the last failed classification after a success; None = fine


class Attempts:
    def __init__(self, gateway, store, source_map, run: Callable[[str], DiscoveryRun],
                 last_run: Callable[[str], tuple[int, datetime] | None],
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), classify: Callable[[str], Any] | None = None,
                 accept_test_data: bool = False):
        self._accept_test_data = accept_test_data
        self._gateway, self._store, self._run, self._last_run, self._now, self._classify = gateway, store, run, last_run, now, classify
        self._map = {s: (i, c) for s, i, c in source_map}
        self._entries: dict[str, _Entry] = {}
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    # -- one attempt ---------------------------------------------------------------------------------------------------
    def discover_now(self, source_code: str) -> DiscoveryRun:
        if self._gateway is None or self._store is None:
            raise DiscoveryError(503, "RUNTIME_NOT_CONFIGURED", "Discovery is not connected to a connector runtime.")
        mapped = self._map.get(source_code)
        if mapped is None:
            raise DiscoveryError(404, "SOURCE_NOT_MAPPED", "The source has no runtime instance in the discovery map.")
        with self._lock:
            if source_code in self._busy:
                raise DiscoveryError(409, "DISCOVERY_IN_PROGRESS", "A discovery of this source is already running.")
            self._busy.add(source_code)
            e = self._entries.setdefault(source_code, _Entry())
        try:
            e.last_at = self._now()
            run = self._attempt(source_code, e, *mapped)
        except GatewayError as exc:
            self._fail(e, exc.code, exc.retry, exc.retry_after)
            if exc.code == "NOT_CONFIGURED":
                raise DiscoveryError(503, "RUNTIME_NOT_CONFIGURED", "Discovery is not connected to a connector runtime.") from None
            raise DiscoveryError(502, "DISCOVERY_FAILED", "The connector runtime could not complete discovery.", reason=exc.code) from None
        except DiscoveryError as exc:
            self._fail(e, exc.code, exc.status == 503)   # a database or store outage is retried; anything else is a stop
            raise
        except Exception:
            self._fail(e, "INTERNAL", True)
            raise
        finally:
            with self._lock:
                self._busy.discard(source_code)
        self._succeed(e, run)
        self._classify_after(source_code, e)
        return run

    def _attempt(self, source_code: str, e: _Entry, instance_id: str, connector_id: str) -> DiscoveryRun:
        if e.held is None:                                   # a held copy means the store failed earlier: do not walk again
            e.held = self._gateway.discover(instance_id)
        try:
            store_checked(self._store, source_code, e.held, expected_connector_id=connector_id, now=self._now,
                          accept_test_data=self._accept_test_data)
        except DiscoveryError:
            raise
        except Exception as exc:                             # the Ingestion error, duck-typed (Discovery never imports that box)
            status = getattr(exc, "status", None)
            if not isinstance(status, int):
                raise
            if status == 503:
                raise DiscoveryError(503, "SERVICE_UNAVAILABLE", "The inventory store is unavailable.") from None
            if status == 404:
                raise DiscoveryError(404, "SOURCE_NOT_FOUND", "The source was not found.") from None
            if status == 403:
                raise DiscoveryError(403, "SOURCE_DISABLED", "The source is disabled.") from None
            raise DiscoveryError(422, "SNAPSHOT_REJECTED", "The snapshot failed the trusted-path checks and was not stored.") from None
        origin = e.held["evidence_origin"]   # the run reads the newest snapshot of this origin (default: a live site)
        run = self._run(source_code) if origin == "live_customer_site" else self._run(source_code, evidence_origin=origin)
        e.held = None
        return run

    def _fail(self, e: _Entry, code: str, retry: bool, retry_after: int | None = None) -> None:
        e.attempts = e.attempts + 1 if e.code == code else 1
        e.code = code
        e.stop = not retry or (code in LIMITED and e.attempts >= SAME_FAILURES_LIMIT)
        e.next_at = None if e.stop else self._now() + min(max(RETRY_WAIT, timedelta(seconds=retry_after or 0)), RETRY_CAP)
        if e.stop:
            e.held = None
        if code == "AUTH_FAILED" or (code in NOISY and e.attempts >= 2):
            logger.warning("discovery keeps failing: %s", code)   # the fixed code only: no body, token or path

    def _succeed(self, e: _Entry, run: DiscoveryRun) -> None:
        e.code, e.attempts, e.stop, e.next_at = None, 0, False, None
        e.ok_at, e.run_id, e.good_at, e.incomplete = self._now(), run.run_id, run.created_at, not run.complete
        if not e.incomplete:
            e.retried = False
        elif not e.retried:
            e.retried, e.next_at = True, e.ok_at + INCOMPLETE_WAIT

    def _classify_after(self, source_code: str, e: _Entry) -> None:
        """Classify the run that just succeeded. A failure here never fails the discovery: the fixed code is logged and kept for health()."""
        if self._classify is None:
            return
        try:
            self._classify(source_code)
            e.class_code = None
        except Exception as exc:
            e.class_code = exc.code if isinstance(exc, DiscoveryError) else "INTERNAL"
            logger.warning("classification after discovery failed: %s", e.class_code)   # the fixed code only

    # -- state and due selection ---------------------------------------------------------------------------------------
    def state(self, source_code: str) -> DiscoveryState:
        e = self._entries.get(source_code) or _Entry()
        last, unknown = None, False
        if e.run_id is None:
            try:
                last = self._last_run(source_code)
            except DiscoveryError:
                unknown = True                               # cannot tell: never claim ok, never claim "no run"
        if e.stop:
            status = "failed"
        elif e.code:
            status = "retrying"
        elif e.ok_at:
            status = "unverified" if e.incomplete else "ok"
        else:
            status = "unverified" if last or unknown else "never_run"
        code = e.code or ("INCOMPLETE" if e.ok_at and e.incomplete else None)
        return DiscoveryState(status, e.run_id if e.run_id is not None else last and last[0],
                              e.good_at or (last[1] if last else None), e.last_at, e.next_at, code, e.attempts)

    def counts(self) -> tuple[int, int]:
        """(failed, retrying) from memory only: cheap and safe for health()."""
        es = [self._entries.get(s) for s in self._map]
        return sum(1 for e in es if e and e.stop), sum(1 for e in es if e and e.code and not e.stop)

    def class_failures(self) -> int:
        return sum(1 for s in self._map if (e := self._entries.get(s)) and e.class_code)

    def sources_due(self) -> list[str]:
        """Mapped sources that need an attempt now: a scheduled retry whose time has come, no run at all (even when the runtime is down:
        the attempt fails and retries), or a runtime that started after the newest run (T2, the restart trigger; an unreachable runtime
        or one that does not say is simply not a reason). Otherwise a source with a run is not re-walked (O5)."""
        if self._gateway is None or self._store is None:
            return []
        now, due, started = self._now(), [], False   # started: the runtime start time, asked at most once per call (None = unknown)
        for source in self._map:
            e = self._entries.get(source) or _Entry()
            if source in self._busy or e.stop:
                continue
            if e.next_at is not None:
                if now >= e.next_at:
                    due.append(source)
            else:
                try:
                    last = e.good_at or (self._last_run(source) or (None, None))[1]   # no database read once this process has a run
                except DiscoveryError:
                    continue                                 # database down or source unknown: nothing to attempt now
                if last is None:
                    due.append(source)
                    continue
                if started is False:
                    started = self._runtime_started_at()
                if started and started > last:
                    due.append(source)
        return due

    def _runtime_started_at(self) -> datetime | None:
        try:
            return self._gateway.runtime_started_at()
        except GatewayError:
            return None                                      # a down runtime is the next tick's business, never a failed source

    def run_due(self) -> dict[str, str]:
        """One tick: each due source, one at a time; an AUTH_FAILED ends the pass. Returns source -> "ok" or the fixed error code (failures are also in the state)."""
        out = {}
        for source in self.sources_due():
            try:
                self.discover_now(source)
                out[source] = "ok"
            except DiscoveryError as exc:
                out[source] = exc.reason or exc.code
                if exc.reason == "AUTH_FAILED":
                    break   # the same token fails for every source, and each wrong try feeds the runtime's lock-out limiter
            except Exception as exc:
                logger.warning("discovery attempt crashed: %s", type(exc).__name__)
                out[source] = "INTERNAL"
        return out
