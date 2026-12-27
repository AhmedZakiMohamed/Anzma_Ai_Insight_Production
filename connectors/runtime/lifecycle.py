"""One connector instance and its standard lifecycle: configure -> initialise -> test -> start -> (run / health) -> stop.

Each instance owns its state, failure counters and run lock, so one instance failing never changes another. Failure handling:
a non-retryable category (authentication, authorization, protocol, data, Core rejection, configuration) opens the circuit at once
(state FAILED, nothing is scheduled until an operator calls ``reset``); a retryable one is retried with backoff until
``max_consecutive_failures`` is reached. Errors are stored as a category and a redacted message only.
"""
from __future__ import annotations

import enum
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from connectors.engine.retry import backoff_seconds
from connectors.sdk import ConnectorFailure, ErrorCategory, classify_exception, redact_text
from connectors.sdk.errors import default_retryable

from .config import ConfigurationError, InstanceConfig, SecretStore, resolve_secrets
from .discovery import DiscoveryError
from .outbox import Outbox, OutboxSink
from .registry import AdapterRegistration

CONFIGURATION = "CONFIGURATION"
_CODE_TO_CATEGORY = {"AUTHENTICATION_FAILED": ErrorCategory.AUTHENTICATION, "AUTHENTICATION": ErrorCategory.AUTHENTICATION,
                     "AUTHORIZATION": ErrorCategory.AUTHORIZATION, "CONNECTION_FAILED": ErrorCategory.CONNECTION,
                     "CONNECTION": ErrorCategory.CONNECTION, "TIMEOUT": ErrorCategory.TIMEOUT,
                     "RATE_LIMITED": ErrorCategory.RATE_LIMITED, "BUSY": ErrorCategory.TIMEOUT}
PROBE_WAIT_SECONDS = 30.0          # how long a health/test call waits for another one on the same instance before giving up


class ProbeBusy(ConnectorFailure):
    """Another health/test call on the same instance did not finish within the wait bound. Retryable (a TIMEOUT), never a connector fault."""

    def __init__(self) -> None:
        super().__init__(ErrorCategory.TIMEOUT, "another health or connection test on this instance did not finish in time")


class State(str, enum.Enum):
    CONFIGURED = "CONFIGURED"      # validated, nothing built
    INITIALIZED = "INITIALIZED"    # connector built, not started
    RUNNING = "RUNNING"            # scheduled
    STOPPED = "STOPPED"
    FAILED = "FAILED"              # circuit open: needs an operator reset


@dataclass(frozen=True)
class RunContext:
    instance_id: str
    now: datetime
    sink: Any                                  # CoreSink; None when the runtime has no Core connection
    cancelled: Callable[[], bool]
    last_success_at: datetime | None


@dataclass(frozen=True)
class SyncOutcome:
    complete: bool = True
    batches_sent: int = 0
    detail: str | None = None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


class Instance:
    def __init__(self, config: InstanceConfig, registration: AdapterRegistration, secrets: SecretStore, sink: Any = None,
                 sink_factory: Callable[[str], Any] | None = None, outbox_dir: str | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.config, self.registration, self._secrets, self._sink = config, registration, secrets, sink
        self._sink_factory = sink_factory
        self._outbox_dir, self._clock = outbox_dir, clock
        self._outbox: Outbox | None = None
        self._delivery: Any = None              # what the adapter's job sees as ``ctx.sink``: the sink itself, or it behind the outbox
        self._lock = threading.RLock()          # guards every field below
        # Serialises the connector's health()/test_connection() for THIS instance (they may share one session or identity at the source).
        # Rules: held only around that one connector call; never acquired while holding ``_lock`` (stop() and the state code never take
        # it); the result is stored under ``_lock`` only AFTER it is released, so the two locks are never nested. A sync job is not covered.
        self._probe = threading.Lock()
        self.probe_wait_seconds = PROBE_WAIT_SECONDS
        self._busy = False                      # a run is in flight: the overlap guard
        self._stop = threading.Event()
        self.state = State.CONFIGURED
        self._connector: Any = None
        self._job: Callable[[RunContext], SyncOutcome] | None = None
        self._sensitive: tuple[str, ...] = ()
        self.consecutive_failures = 0
        self.runs = 0
        self.skipped_overlaps = 0
        self.next_run_at: datetime | None = None
        self.last_success_at: datetime | None = None
        self.last_run_at: datetime | None = None
        self.last_complete: bool | None = None
        self.last_error: dict[str, Any] | None = None
        self.last_health: dict[str, Any] | None = None
        self.last_test: dict[str, Any] | None = None

    def __repr__(self) -> str:
        return f"Instance({self.config.instance_id!r}, {self.state.value})"

    # ----------------------------------------------------------------------------------------------- errors
    def _record_error(self, category: str, message: str, at: datetime) -> None:
        self.last_error = {"category": category, "message": redact_text(message, self._sensitive), "at": at.isoformat()}

    def _fail(self, category: ErrorCategory | str, message: str, now: datetime, *, retryable: bool) -> None:
        """Count a failure; retry with backoff while allowed, otherwise open the circuit. Caller holds the lock."""
        self.consecutive_failures += 1
        self._record_error(category.value if isinstance(category, ErrorCategory) else category, message, now)
        if not retryable or self.consecutive_failures >= self.config.max_consecutive_failures:
            self.state, self.next_run_at = State.FAILED, None
        else:
            delay = min(backoff_seconds(self.consecutive_failures - 1), self.config.interval_seconds)
            self.next_run_at = now + timedelta(seconds=delay)

    def _classify(self, exc: BaseException) -> tuple[ErrorCategory, bool]:
        category = classify_exception(exc)
        retryable = getattr(exc, "retryable", None)
        return category, default_retryable(category) if retryable is None else bool(retryable)

    @contextmanager
    def _probing(self):
        """Wait (bounded) for this instance's probe lock around one health/test call; ``ProbeBusy`` if it is not free in time."""
        if not self._probe.acquire(timeout=self.probe_wait_seconds):
            raise ProbeBusy()
        try:
            yield
        finally:
            self._probe.release()

    # -------------------------------------------------------------------------------------------- lifecycle
    def initialize(self) -> None:
        """Resolve secrets, build the connector and check it honours the lifecycle protocol. Allowed from CONFIGURED/STOPPED."""
        with self._lock:
            if self.state not in (State.CONFIGURED, State.STOPPED, State.INITIALIZED):
                raise RuntimeError(f"cannot initialise an instance in state {self.state.value}")
            if self._connector is not None:
                self.state = State.INITIALIZED
                return
            now = datetime.now(timezone.utc)
            secrets: dict[str, str] = {}
            try:
                secrets = resolve_secrets(self.config, self._secrets)
                self._sensitive = tuple(secrets.values())
                if self.config.core_key_ref:        # this instance's own Core key: it is resolved here, kept only inside its sink
                    if self._sink_factory is None:
                        raise ConfigurationError("this runtime cannot build a per-instance Core connection")
                    core_key = self._secrets.resolve(self.config.core_key_ref)
                    self._sensitive += (core_key,)
                    self._sink = self._sink_factory(core_key)
                self._delivery = self._sink
                if self._outbox_dir and self._sink is not None and self.registration.durable_outbox:
                    self._outbox = Outbox(os.path.join(self._outbox_dir, self.config.instance_id), max_hours=self.config.outbox_max_hours,
                                          max_bytes=self.config.outbox_max_bytes, clock=self._clock)
                    self._delivery = OutboxSink(self._outbox, self._sink)
                if self.registration.instance_aware:         # opt-in only: other adapters are built exactly as before
                    connector = self.registration.build(dict(self.config.settings), secrets, instance_id=self.config.instance_id)
                else:
                    connector = self.registration.build(dict(self.config.settings), secrets)
                for method in ("test_connection", "health"):
                    if not callable(getattr(connector, method, None)):
                        raise ConfigurationError(f"the adapter does not implement {method}")
                job = (self.registration.build_sync(connector, dict(self.config.settings))
                       if self.registration.build_sync else None)
            except Exception as exc:   # noqa: BLE001 - the message is redacted; the type is not guessed into a category
                self._fail(CONFIGURATION, f"{type(exc).__name__}: {exc}", now, retryable=False)
                raise ConfigurationError("the instance could not be initialised; see its status") from None
            self._connector, self._job = connector, job
            self.state = State.INITIALIZED

    def test_connection(self) -> dict[str, Any]:
        """Run the adapter's read-only connection test. Records the result; never changes the schedule."""
        if self._connector is None:
            self.initialize()
        with self._lock:
            connector = self._connector
        now = datetime.now(timezone.utc)
        try:
            with self._probing():
                result = connector.test_connection()
            outcome = {"ok": bool(result.ok), "checked_at": result.checked_at, "error_code": result.error_code,
                       "latency_ms": result.latency_ms}
        except ProbeBusy:           # not a result about the source: reported to the caller, never stored as the last test
            return {"ok": False, "checked_at": now.isoformat(), "error_code": "BUSY", "latency_ms": None}
        except Exception as exc:   # noqa: BLE001
            category, _ = self._classify(exc)
            outcome = {"ok": False, "checked_at": now.isoformat(), "error_code": category.value, "latency_ms": None}
        with self._lock:
            self.last_test = outcome
        return outcome

    def start(self, now: datetime | None = None) -> None:
        """Initialise if needed, prove the connection, then schedule. A failed test leaves the instance FAILED or STOPPED, never RUNNING."""
        now = _utc(now or datetime.now(timezone.utc))
        with self._lock:
            if self.state == State.RUNNING:
                return
            if self.state == State.FAILED:
                raise RuntimeError("the instance is FAILED; reset it before starting")
        self.initialize()
        self._stop.clear()
        result = self.test_connection()
        with self._lock:
            if not result["ok"]:
                code = result["error_code"] or "CONNECTION_FAILED"
                category = _CODE_TO_CATEGORY.get(code, ErrorCategory.UNCLASSIFIED)
                self._fail(category, "connection test failed", now, retryable=default_retryable(category))
                if self.state != State.FAILED:
                    self.state = State.STOPPED
                raise ConnectionError("connection test failed; see the instance status")
            self.consecutive_failures, self.last_error = 0, None
            self.state, self.next_run_at = State.RUNNING, now

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop scheduling and ask any running job to wind down. True when no run is still in flight afterwards."""
        self._stop.set()
        deadline = datetime.now(timezone.utc) + timedelta(seconds=timeout)
        with self._lock:
            if self.state in (State.RUNNING, State.INITIALIZED):
                self.state = State.STOPPED
            self.next_run_at = None
        while datetime.now(timezone.utc) < deadline:
            with self._lock:
                if not self._busy:
                    break
            threading.Event().wait(0.01)
        with self._lock:
            idle = not self._busy
            if idle and self._connector is not None:
                closer = getattr(self._connector, "close", None)
                if callable(closer):
                    try:
                        closer()
                    except Exception:   # noqa: BLE001 - a failing close must not block the stop
                        pass
        return idle

    def reset(self) -> None:
        """Operator action: leave FAILED/STOPPED with a clean slate (the connector is rebuilt from configuration on next start)."""
        with self._lock:
            if self._busy:
                raise RuntimeError("cannot reset while a run is in flight")
            if self.state == State.RUNNING:
                raise RuntimeError("stop the instance before resetting it")
            self._connector = self._job = None
            self.state, self.consecutive_failures, self.last_error, self.next_run_at = State.CONFIGURED, 0, None, None

    # ----------------------------------------------------------------------------------- persisted operational state
    def persistable(self) -> dict[str, Any]:
        """The only state that survives a restart (owner decision D2): circuit, failure count, last success time, last error CATEGORY."""
        with self._lock:
            return {"circuit_open": self.state == State.FAILED, "consecutive_failures": self.consecutive_failures,
                    "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
                    "last_error_category": self.last_error["category"] if self.last_error else None}

    def restore(self, *, circuit_open: bool, consecutive_failures: int, last_success_at: datetime | None,
                last_error_category: str | None) -> None:
        """Apply saved state to a freshly configured instance (never to one that has run). An open circuit stays open: it needs ``reset``."""
        with self._lock:
            if self.state != State.CONFIGURED or self.runs or self._connector is not None:
                raise RuntimeError("state can only be restored into a freshly configured instance")
            self.consecutive_failures = consecutive_failures
            self.last_success_at = last_success_at
            if last_error_category or circuit_open:
                self.last_error = {"category": last_error_category or "UNCLASSIFIED",
                                   "message": "restored from saved state; the original details are not kept", "at": None}
            if circuit_open:
                self.state, self.next_run_at = State.FAILED, None

    def health(self) -> dict[str, Any]:
        if self._connector is None:
            self.initialize()
        with self._lock:
            connector = self._connector
        now = datetime.now(timezone.utc)
        try:
            with self._probing():
                h = connector.health()
            result = {"status": h.status, "checked_at": h.checked_at, "error_code": h.error_code, "latency_ms": h.latency_ms}
        except ProbeBusy:           # the last KNOWN result, marked stale (never stored as new), or UNKNOWN when there is none: no guess
            with self._lock:
                last = dict(self.last_health) if self.last_health else None
            return {**(last or {"status": "UNKNOWN", "checked_at": now.isoformat(), "error_code": "BUSY", "latency_ms": None}), "stale": True}
        except Exception as exc:   # noqa: BLE001
            category, _ = self._classify(exc)
            result = {"status": "DISCONNECTED", "checked_at": now.isoformat(), "error_code": category.value, "latency_ms": None}
        with self._lock:
            self.last_health = result
        return result

    # ------------------------------------------------------------------------------------------------ runs
    def claim(self, now: datetime) -> bool:
        """Atomically take the right to run once. False when not due, not running, or a run is already in flight."""
        with self._lock:
            if self.state != State.RUNNING or self.next_run_at is None or _utc(now) < self.next_run_at:
                return False
            if self._busy:
                self.skipped_overlaps += 1
                return False
            self._busy = True
            return True

    @contextmanager
    def discovering(self):
        """Hold the one-run-at-a-time slot for a discovery walk: yields ``(connector, stop-signal)``. Only a RUNNING instance with a built connector."""
        with self._lock:
            if self.state != State.RUNNING or self._connector is None:
                raise DiscoveryError("INSTANCE_NOT_READY")
            if self._busy:
                raise DiscoveryError("INSTANCE_BUSY")
            self._busy, connector = True, self._connector
        try:
            yield connector, self._stop.is_set
        finally:
            with self._lock:
                self._busy = False

    def execute(self, now: datetime) -> dict[str, Any]:
        """Run one scheduled unit (sync job if the adapter has one, otherwise a health poll). Call only after ``claim``."""
        now = _utc(now)
        try:
            with self._lock:
                connector, job, last_ok = self._connector, self._job, self.last_success_at
            try:
                if job is not None:
                    if self._outbox is not None:       # deliver any backlog first, so it arrives even when this interval reads nothing
                        self._delivery.drain()
                    out = job(RunContext(self.config.instance_id, now, self._delivery, self._stop.is_set, last_ok))
                    if not isinstance(out, SyncOutcome):
                        raise TypeError("a sync job must return a SyncOutcome")
                    failure, complete, detail = None, out.complete, out.detail
                else:
                    with self._probing():
                        h = connector.health()
                    with self._lock:
                        self.last_health = {"status": h.status, "checked_at": h.checked_at, "error_code": h.error_code,
                                            "latency_ms": h.latency_ms}
                    if h.status in ("CONNECTED", "DEGRADED"):
                        failure, complete, detail = None, h.status == "CONNECTED", h.message
                    else:
                        category = _CODE_TO_CATEGORY.get(h.error_code or "", ErrorCategory.UNCLASSIFIED)
                        failure = (category, "health check failed", default_retryable(category))
                        complete = detail = None
            except Exception as exc:   # noqa: BLE001 - classified; text is redacted when stored
                category, retryable = self._classify(exc)
                failure, complete, detail = (category, f"{type(exc).__name__}: {exc}", retryable), None, None
            with self._lock:
                self.runs += 1
                self.last_run_at = now
                if failure is None:
                    self.consecutive_failures, self.last_error = 0, None
                    self.last_success_at, self.last_complete = now, complete
                    if self.state == State.RUNNING:
                        self.next_run_at = now + timedelta(seconds=self.config.interval_seconds)
                    return {"ok": True, "complete": complete, "detail": detail}
                if self.state == State.RUNNING:
                    self._fail(failure[0], failure[1], now, retryable=failure[2])
                return {"ok": False, "category": failure[0].value, "state": self.state.value}
        finally:
            with self._lock:
                self._busy = False

    def _mode(self) -> str:
        """What this INSTANCE does on its schedule: a sync job (configured per instance), a health poll, or unknown until initialised."""
        if self._job is not None:
            return "sync"
        return "health" if self._connector is not None else "unknown"

    def status(self) -> Mapping[str, Any]:
        """A credential-free snapshot."""
        with self._lock:
            iso = lambda v: v.isoformat() if v else None
            return {"instance_id": self.config.instance_id, "adapter_id": self.config.adapter_id, "state": self.state.value,
                    "interval_seconds": self.config.interval_seconds, "runs": self.runs,
                    "skipped_overlaps": self.skipped_overlaps, "consecutive_failures": self.consecutive_failures,
                    "running_now": self._busy, "mode": self._mode(),
                    "next_run_at": iso(self.next_run_at), "last_run_at": iso(self.last_run_at),
                    "last_success_at": iso(self.last_success_at), "last_complete": self.last_complete,
                    "last_error": dict(self.last_error) if self.last_error else None,
                    "last_health": dict(self.last_health) if self.last_health else None,
                    "last_test": dict(self.last_test) if self.last_test else None,
                    "outbox": self._outbox.stats() if self._outbox else None}
