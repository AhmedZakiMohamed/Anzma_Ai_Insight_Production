"""The runtime as a service: ``python -m connectors.runtime``. Loads instance files, restores saved state, runs the scheduler, serves the
operator surface, and shuts down gracefully on SIGTERM or SIGINT.

Startup: take the single-writer state lock (one runtime per site) -> read saved state -> load instance files (a bad file is reported and skipped)
-> validate and add each instance -> restore its saved state if the configuration digest still matches -> serve the operator surface -> start
every instance that is not restored with an open circuit (an adapter's own start checks apply: for example an unapproved Site Mapping stops the
instance before any source is contacted) -> run the scheduler. Instances start one after another, so a slow source delays the ones after it by at
most its own connection timeout (staggering belongs to the reliability work package).
"""
from __future__ import annotations

import logging
import os
import signal
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .config import ConfigurationError, EnvSecretStore, SecretStore
from .connection_test import ConnectionTester, DestinationPolicy
from .core_sink import CoreSink, HttpCoreSink
from .discovery import Discoverer
from .engine import RuntimeEngine
from .instance_files import LoadError, load_directory
from .lifecycle import State
from .operator_api import OperatorServer, prepare_transport
from .registry import ConnectorRegistry
from .secret_files import FileSecretStore
from .state_store import StateDirectoryBusy, StateStore

log = logging.getLogger("anzma.connectors.runtime")
MIN_TOKEN_LENGTH = 32


class ServiceConfigError(RuntimeError):
    """The service environment is incomplete or invalid. Messages name variables, never values."""


def _public_status(status: Mapping[str, Any]) -> dict[str, Any]:
    """The operator view of one instance: the lifecycle status WITHOUT the stored error message (category and time only)."""
    out = dict(status)
    error = out.get("last_error")
    out["last_error"] = {"category": error["category"], "at": error["at"]} if error else None
    return out


@dataclass(frozen=True)
class ServiceConfig:
    config_dir: str
    state_dir: str
    core_url: str
    core_key_ref: str = "core_api_key"
    operator_token_ref: str = "operator_token"
    secrets_mode: str = "files"
    secrets_dir: str = ""
    bind: str = "127.0.0.1"
    port: int = 18113
    max_workers: int = 4
    shutdown_seconds: float = 30.0
    operator_tls_cert_file: str = ""
    operator_tls_key_file: str = ""
    operator_tls_client_ca_file: str = ""
    operator_insecure_http: bool = False
    core_allow_http_hosts: tuple[str, ...] = ()      # internal hosts (e.g. the compose service name) that may be reached over plain HTTP
    discovery_token_ref: str = "discovery_token"     # unresolved = discovery disabled (the discover route answers 503)
    discovery_walk_seconds: int = 600

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ServiceConfig":
        env = os.environ if environ is None else environ
        missing = [n for n in ("ANZMA_RUNTIME_CONFIG_DIR", "ANZMA_RUNTIME_STATE_DIR", "ANZMA_CORE_URL") if not env.get(n)]
        if missing:
            raise ServiceConfigError(f"required variable(s) not set: {', '.join(missing)}")
        mode = env.get("ANZMA_SECRETS_MODE", "files")
        if mode not in ("files", "env"):
            raise ServiceConfigError("ANZMA_SECRETS_MODE must be 'files' or 'env'")
        if mode == "files" and not env.get("ANZMA_SECRETS_DIR"):
            raise ServiceConfigError("ANZMA_SECRETS_DIR must be set when ANZMA_SECRETS_MODE is 'files'")
        try:
            port = int(env.get("ANZMA_RUNTIME_PORT", "18113"))
            workers = int(env.get("ANZMA_RUNTIME_MAX_WORKERS", "4"))
            shutdown = float(env.get("ANZMA_RUNTIME_SHUTDOWN_SECONDS", "30"))
        except ValueError:
            raise ServiceConfigError("ANZMA_RUNTIME_PORT, _MAX_WORKERS and _SHUTDOWN_SECONDS must be numbers") from None
        if not 0 <= port <= 65535 or not 1 <= workers <= 64 or not 1 <= shutdown <= 600:
            raise ServiceConfigError("ANZMA_RUNTIME_PORT must be 0-65535, _MAX_WORKERS 1-64 and _SHUTDOWN_SECONDS 1-600")
        try:
            walk = int(env.get("ANZMA_DISCOVERY_WALK_SECONDS", "600"))
        except ValueError:
            walk = 0
        if not 30 <= walk <= 3600:
            raise ServiceConfigError("ANZMA_DISCOVERY_WALK_SECONDS must be a number from 30 to 3600")
        flag = env.get("ANZMA_OPERATOR_INSECURE_HTTP", "").strip().lower()
        if flag not in ("", "0", "false", "1", "true"):
            raise ServiceConfigError("ANZMA_OPERATOR_INSECURE_HTTP must be 1, true, 0 or false")
        return cls(env["ANZMA_RUNTIME_CONFIG_DIR"], env["ANZMA_RUNTIME_STATE_DIR"], env["ANZMA_CORE_URL"],
                   env.get("ANZMA_CORE_API_KEY_REF", "core_api_key"), env.get("ANZMA_OPERATOR_TOKEN_REF", "operator_token"),
                   mode, env.get("ANZMA_SECRETS_DIR", ""), env.get("ANZMA_RUNTIME_BIND", "127.0.0.1"), port, workers, shutdown,
                   env.get("ANZMA_OPERATOR_TLS_CERT_FILE", ""), env.get("ANZMA_OPERATOR_TLS_KEY_FILE", ""),
                   env.get("ANZMA_OPERATOR_TLS_CLIENT_CA_FILE", ""), flag in ("1", "true"),
                   tuple(h.strip().lower() for h in env.get("ANZMA_CORE_ALLOW_HTTP_HOSTS", "").split(",") if h.strip()),
                   env.get("ANZMA_DISCOVERY_TOKEN_REF", "discovery_token"), walk)

    def secret_store(self) -> SecretStore:
        if self.secrets_mode == "files":
            return FileSecretStore(self.secrets_dir)
        log.warning("secrets come from environment variables: for development and tests only")
        return EnvSecretStore()


class RuntimeService:
    def __init__(self, config_dir: str, state_dir: str, registry: ConnectorRegistry, secrets: SecretStore, sink: CoreSink | None, *,
                 sink_factory: Callable[[str], CoreSink] | None = None, operator_token: str, bind: str = "127.0.0.1", port: int = 18113, max_workers: int = 4, shutdown_seconds: float = 30.0,
                 poll_seconds: float = 1.0, save_seconds: float = 1.0, clock: Callable[[], datetime] | None = None,
                 tls_cert_file: str = "", tls_key_file: str = "", tls_client_ca_file: str = "", insecure_http: bool = False,
                 discovery_token: str = "", discovery_walk_seconds: float = 600.0,
                 connection_policy: DestinationPolicy | None = None, ca_dir: str = "/etc/anzma-runtime/ca"):
        if not isinstance(operator_token, str) or not operator_token.isascii() or len(operator_token) < MIN_TOKEN_LENGTH:
            raise ServiceConfigError(f"the operator token must be ASCII and at least {MIN_TOKEN_LENGTH} characters")
        if discovery_token and (not isinstance(discovery_token, str) or not discovery_token.isascii() or len(discovery_token) < MIN_TOKEN_LENGTH):
            raise ServiceConfigError(f"the discovery token must be ASCII and at least {MIN_TOKEN_LENGTH} characters")
        if discovery_token and discovery_token == operator_token:
            raise ServiceConfigError("the discovery token and the operator token must be different secrets")
        try:    # validated before anything starts: a bad transport setting never leaves a lock taken or an instance running
            self._transport, self._tls_context = prepare_transport(bind, tls_cert_file, tls_key_file, tls_client_ca_file, insecure_http)
        except ValueError as exc:
            raise ServiceConfigError(str(exc)) from None
        self._config_dir, self._token, self._bind, self._port = config_dir, operator_token, bind, port
        self._discovery_token, self._discoverer = discovery_token, Discoverer(discovery_walk_seconds)
        self._registry, self._shutdown_seconds, self._save_seconds = registry, shutdown_seconds, save_seconds
        self.store = StateStore(state_dir)
        self.engine = RuntimeEngine(registry, secrets, sink, sink_factory=sink_factory, max_workers=max_workers, poll_seconds=poll_seconds,
                                    outbox_dir=os.path.join(state_dir, "outbox"), **({"clock": clock} if clock else {}))
        self._digests: dict[str, str] = {}
        self._config_errors: list[LoadError] = []
        self._state_warning: str | None = None
        self._phase, self._started_at = "created", None
        self._saved: dict[str, dict[str, Any]] | None = None
        self._save_failed = False
        self._save_lock = threading.Lock()
        self._stop_saver = threading.Event()
        self._saver: threading.Thread | None = None
        self._operator: OperatorServer | None = None
        # The guided connection check (candidate settings, never a configured instance): same registry, its own destination policy.
        self.connection_tester = ConnectionTester(registry, connection_policy or DestinationPolicy(), ca_dir=ca_dir)

    # ------------------------------------------------------------------------------------------------ startup
    def start(self) -> None:
        self.store.acquire()            # StateDirectoryBusy when another runtime holds the directory
        try:
            saved, self._state_warning = self.store.load()
            if self._state_warning:
                log.warning("%s", self._state_warning)
            loaded, self._config_errors = load_directory(self._config_dir, self._registry)
            for item in loaded:
                try:
                    instance = self.engine.add_instance(item.config)
                except Exception as exc:    # noqa: BLE001 - one instance never blocks the others
                    self._config_errors.append(LoadError(item.file, str(exc)[:300] if isinstance(exc, ConfigurationError) else type(exc).__name__))
                    continue
                self._digests[item.config.instance_id] = item.digest
                entry = saved.get(item.config.instance_id)
                if entry and entry["config_digest"] == item.digest:
                    seen = entry["last_success_at"]
                    instance.restore(circuit_open=entry["circuit_open"], consecutive_failures=entry["consecutive_failures"],
                                     last_success_at=datetime.fromisoformat(seen) if seen else None,
                                     last_error_category=entry["last_error_category"])
                elif entry:
                    log.info("saved state for instance %s discarded: its configuration changed", item.config.instance_id)
            for error in self._config_errors:
                log.error("instance file %s skipped: %s", error.file, error.error)
            self._phase, self._started_at = "starting", datetime.now(timezone.utc)
            self._operator = OperatorServer(self, self._token, self._bind, self._port, self._tls_context, self._discovery_token)
            self._operator.start()
            if self._transport == "http-insecure":
                log.warning("INSECURE: the operator surface is served over plain HTTP (insecure flag set); development only")
            else:
                log.info("operator surface transport: %s", self._transport)
            for instance_id in sorted(self._digests):
                self._start_instance(instance_id)
            self.engine.run_scheduler()
            self._saver = threading.Thread(target=self._save_loop, name="anzma-state-saver", daemon=True)
            self._saver.start()
            self._phase = "running"
            log.info("runtime running: %d instance(s) loaded, %d file(s) skipped", len(self._digests), len(self._config_errors))
        except BaseException:
            self._abort()
            raise

    def _start_instance(self, instance_id: str) -> None:
        if self.engine.status(instance_id)["state"] == State.FAILED.value:
            log.warning("instance %s keeps its saved open circuit: reset it through the operator surface to try again", instance_id)
            return
        try:
            self.engine.start(instance_id)
        except Exception as exc:    # noqa: BLE001 - the instance records its own failure; the type is all that is logged
            log.warning("instance %s did not start (%s); see its status", instance_id, type(exc).__name__)

    def _abort(self) -> None:
        if self._operator:
            self._operator.stop()
        self.engine.shutdown()
        self.store.release()

    # ------------------------------------------------------------------------------------------------ persisted state
    def _entries(self) -> dict[str, dict[str, Any]]:
        out = {}
        for instance_id, digest in self._digests.items():
            try:
                out[instance_id] = {"config_digest": digest, **self.engine._get(instance_id).persistable()}
            except KeyError:
                continue
        return out

    def persist_now(self) -> None:
        with self._save_lock:
            entries = self._entries()
            if entries == self._saved:
                return
            try:
                self.store.save(entries)
                self._saved = entries
                if self._save_failed:
                    log.info("state file writable again")
                self._save_failed = False
            except OSError:
                if not self._save_failed:
                    log.error("the state file could not be written; will keep retrying")
                self._save_failed = True

    def _save_loop(self) -> None:
        while not self._stop_saver.wait(self._save_seconds):
            try:
                self.persist_now()
            except Exception as exc:    # noqa: BLE001 - the saver must outlive any one failure
                log.error("state saver failed (%s)", type(exc).__name__)

    # ------------------------------------------------------------------------------------------------ operator view
    def started_at(self) -> str | None:
        return self._started_at.isoformat() if self._started_at else None

    def snapshot(self) -> dict[str, Any]:
        """One in-memory snapshot of the service and every instance. The operator JSON is exactly this; the metrics text (work package P7-3)
        must be derived from the same structure."""
        return {"generated_at": datetime.now(timezone.utc).isoformat(),
                "service": {"phase": self._phase, "started_at": self._started_at.isoformat() if self._started_at else None,
                            "instances_loaded": len(self._digests), "state_warning": self._state_warning,
                            "operator_transport": self._transport,
                            "config_errors": [{"file": e.file, "error": e.error} for e in self._config_errors]},
                "instances": [_public_status(s) for s in sorted(self.engine.statuses(), key=lambda s: s["instance_id"])]}

    def instance_snapshot(self, instance_id: str) -> dict[str, Any] | None:
        try:
            return _public_status(self.engine.status(instance_id))
        except KeyError:
            return None

    def action(self, instance_id: str, name: str) -> dict[str, Any]:
        """Run one operator action; raises what the lifecycle raises (KeyError, RuntimeError, ConfigurationError, ConnectionError)."""
        result: dict[str, Any] = {}
        try:
            if name == "start":
                self.engine.start(instance_id)
            elif name == "stop":
                result["stopped"] = self.engine.stop(instance_id)
            elif name == "reset":
                self.engine.reset(instance_id)
            elif name == "test-connection":
                result["result"] = self.engine.test_connection(instance_id)
            else:
                raise KeyError(name)
            return {**result, "instance": self.instance_snapshot(instance_id)}
        finally:
            self.persist_now()

    def discover(self, instance_id: str) -> dict[str, Any]:
        """One bounded read-only walk of the instance's source: the inventory/1.2 snapshot mapping. KeyError for an unknown instance, ``DiscoveryError`` otherwise."""
        return self._discoverer.discover(self.engine._get(instance_id))

    @property
    def operator_port(self) -> int | None:
        return self._operator.port if self._operator else None

    # ------------------------------------------------------------------------------------------------ shutdown
    def shutdown(self) -> bool:
        """Stop gracefully within the budget. True when no run was still in flight; False means a run did not wind down in time."""
        if self._phase in ("stopping", "stopped"):
            return True
        self._phase = "stopping"
        deadline = time.monotonic() + self._shutdown_seconds
        if self._operator:
            self._operator.stop()
        self._stop_saver.set()
        instances = [self.engine._get(i) for i in sorted(self._digests)]
        for instance in instances:               # first pass: nothing new is scheduled and every running job is asked to wind down
            instance.stop(timeout=0.0)
        clean = True
        for instance in instances:               # second pass: wait, within the one shared budget, for runs in flight
            clean = instance.stop(timeout=max(0.0, deadline - time.monotonic())) and clean
        self.engine.scheduler.shutdown(wait=False)
        if self._saver:
            self._saver.join(timeout=5)
        self.persist_now()
        self.store.release()
        self._phase = "stopped"
        if not clean:
            log.error("shutdown budget reached with a run still in flight")
        return clean


def create_service(cfg: ServiceConfig, registry: ConnectorRegistry, secrets: SecretStore | None = None,
                   environ: Mapping[str, str] | None = None) -> RuntimeService:
    """Wire a service from its environment configuration. The default Core key (optional), each instance's own Core key and the operator
    token all resolve through the same secret store as every instance credential."""
    secrets = secrets or cfg.secret_store()
    hosts = cfg.core_allow_http_hosts
    try:
        core_key = secrets.resolve(cfg.core_key_ref)
    except ConfigurationError:
        core_key = None      # no default key: every instance must then name its own ``core_key_ref`` (a Core key belongs to ONE source)
        log.info("no default Core key (%s): instances must set core_key_ref", cfg.core_key_ref)
    try:
        token = secrets.resolve(cfg.operator_token_ref)
    except ConfigurationError:
        raise ServiceConfigError("the operator token reference could not be resolved") from None
    try:
        discovery_token = secrets.resolve(cfg.discovery_token_ref).strip()      # the same strip Core applies to its copy of the file
    except ConfigurationError:
        discovery_token = ""         # no token file: discovery is disabled, the operator surface works as before
        log.info("no discovery token (%s): the discover route is disabled", cfg.discovery_token_ref)
    try:
        sink = HttpCoreSink(cfg.core_url, core_key, allow_http_hosts=hosts) if core_key else None
        HttpCoreSink(cfg.core_url, "x" * 8, allow_http_hosts=hosts)       # validates the Core URL even when there is no default key
    except ValueError as exc:
        raise ServiceConfigError(str(exc)) from None
    return RuntimeService(cfg.config_dir, cfg.state_dir, registry, secrets, sink, operator_token=token,
                          sink_factory=lambda key: HttpCoreSink(cfg.core_url, key, allow_http_hosts=hosts),
                          bind=cfg.bind, port=cfg.port, max_workers=cfg.max_workers, shutdown_seconds=cfg.shutdown_seconds,
                          tls_cert_file=cfg.operator_tls_cert_file, tls_key_file=cfg.operator_tls_key_file,
                          tls_client_ca_file=cfg.operator_tls_client_ca_file, insecure_http=cfg.operator_insecure_http,
                          discovery_token=discovery_token, discovery_walk_seconds=cfg.discovery_walk_seconds,
                          connection_policy=DestinationPolicy.from_env(os.environ if environ is None else environ),
                          ca_dir=(os.environ if environ is None else environ).get("ANZMA_RUNTIME_CA_DIR", "/etc/anzma-runtime/ca"))


def main(environ: Mapping[str, str] | None = None) -> int:
    """Exit codes: 0 clean stop, 1 stopped with a run still in flight, 2 could not start."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    try:
        from .builtin import default_registry     # imported here: the service module itself names no adapter
        service = create_service(ServiceConfig.from_env(environ), default_registry(), environ=environ)
        service.start()
    except (ServiceConfigError, ConfigurationError, StateDirectoryBusy, ValueError, OSError) as exc:
        log.error("the runtime cannot start: %s", exc)
        return 2
    stop.wait()
    log.info("shutdown requested")
    return 0 if service.shutdown() else 1
