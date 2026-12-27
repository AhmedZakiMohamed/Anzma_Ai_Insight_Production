"""The runtime's operator surface: a small authenticated HTTP API for the internal network (never publish this port).

Every path except ``/livez`` (a bare liveness answer, no data) needs ``Authorization: Bearer <operator token>``. The surface only reads
status and controls the runtime's OWN instances (start, stop, reset, connection test); it cannot write to any vendor system. Status is the
service snapshot (see ``RuntimeService.snapshot``): it carries no credential, payload, host, point id or raw error message.
A second secret, the discovery token, is valid ONLY on ``POST /v1/instances/{id}/discover`` (one blocking read of the source tree, answered as an
inventory snapshot; docs/RUNTIME_DEPLOYMENT.md section 8); the operator token is accepted there too. The discovery token gets 403 anywhere else.

Transport (owner decision D10): native TLS (standard library ``ssl``, TLS 1.2 or newer, certificate and key from mounted files, optional
client-certificate verification). Plain HTTP is served only on loopback, or beyond it only with the explicit development-only insecure flag,
which is logged loudly. The TLS handshake runs in the per-connection thread under a timeout, so a stalled handshake never blocks other clients.

Audit (owner slice P7-2 A4): one ``audit`` line per control request and per authentication failure on the ``anzma.connectors.audit`` logger,
built only from fixed vocabulary and validated values (never the supplied token, header, raw path or query). ``actor`` is ``operator`` because
there is one shared token today; named tokens with roles are a later item (A5), and will make the actor the token's name.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import re
import ssl
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .config import INSTANCE_ID, ConfigurationError
from .discovery import REPLY_CAP_BYTES, DiscoveryError

log = logging.getLogger("anzma.connectors.runtime")
audit_log = logging.getLogger("anzma.connectors.audit")
MAX_BODY_BYTES = 1024
MAX_TEST_BODY_BYTES = 16384      # the one request that carries a body: a candidate connection to test (settings and in-memory secrets)
HANDSHAKE_SECONDS = 10
MAX_FAILURES = 5          # wrong tokens allowed per client address per window; then 429 until the window passes
FAILURE_WINDOW_SECONDS = 60
MAX_TRACKED_CLIENTS = 1024
ACTIONS = ("start", "stop", "reset", "test-connection")
CONNECTION_TEST_PATH = "/v1/connection-tests"
ACTOR = "operator"
DISCOVERY_ACTOR = "discovery"
_INSTANCE_PATH = re.compile(r"/v1/instances/([^/]+)(?:/([a-z-]+))?")
_SAFE_CALLER = re.compile(r"[^0-9A-Za-z.:_-]")
_OUTCOME = {200: "ok", 401: "denied", 403: "denied", 429: "rate_limited", 404: "not_found", 405: "rejected", 409: "conflict", 411: "rejected",
            413: "rejected", 422: "rejected", 500: "error", 502: "failed", 503: "unavailable", 504: "failed"}


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False        # any other name is not known to be loopback


class FailureLimiter:
    """In-memory, per client address: too many wrong tokens in a window are answered 429 (even with the right token) until it passes."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failures: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, address: str, now: float) -> deque:
        times = self._failures.get(address)
        while times and now - times[0] >= FAILURE_WINDOW_SECONDS:
            times.popleft()
        if not times:
            self._failures.pop(address, None)
        return times or deque()

    def retry_after(self, address: str) -> int:
        """Seconds to wait, or 0 when the address may try."""
        with self._lock:
            now = self._clock()
            times = self._recent(address, now)
            return max(1, int(FAILURE_WINDOW_SECONDS - (now - times[0]) + 1)) if len(times) >= MAX_FAILURES else 0

    def record_failure(self, address: str) -> None:
        with self._lock:
            now = self._clock()
            if address not in self._failures and len(self._failures) >= MAX_TRACKED_CLIENTS:
                for old in [a for a in self._failures if not self._recent(a, now)]:   # drop expired entries first
                    self._failures.pop(old, None)
                if len(self._failures) >= MAX_TRACKED_CLIENTS:
                    self._failures.pop(next(iter(self._failures)))                   # then the oldest client: memory stays bounded
            self._failures.setdefault(address, deque()).append(now)


def build_tls_context(cert_file: str, key_file: str, client_ca_file: str = "") -> ssl.SSLContext:
    """Server-side TLS context. Errors never include a path or key material."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(cert_file, key_file)
    except (ssl.SSLError, OSError, ValueError):
        raise ValueError("the operator TLS certificate and key could not be loaded") from None
    if client_ca_file:
        try:
            context.load_verify_locations(cafile=client_ca_file)
        except (ssl.SSLError, OSError, ValueError):
            raise ValueError("the operator TLS client CA file could not be loaded") from None
        context.verify_mode = ssl.CERT_REQUIRED
    return context


def prepare_transport(bind: str, cert_file: str = "", key_file: str = "", client_ca_file: str = "",
                      insecure_http: bool = False) -> tuple[str, ssl.SSLContext | None]:
    """Validate the transport settings before anything starts: ``(mode, context)``. Mode: tls, mtls, http-loopback or http-insecure."""
    if bool(cert_file) != bool(key_file):
        raise ValueError("the operator TLS certificate file and key file must be set together")
    if client_ca_file and not cert_file:
        raise ValueError("a client CA file needs the operator TLS certificate and key")
    if cert_file:
        if insecure_http:
            raise ValueError("the insecure HTTP flag cannot be combined with TLS")
        return ("mtls" if client_ca_file else "tls"), build_tls_context(cert_file, key_file, client_ca_file)
    if insecure_http:
        return "http-insecure", None
    if not is_loopback(bind):
        raise ValueError("plain HTTP beyond loopback is refused: configure operator TLS (or, for development only, the insecure HTTP flag)")
    return "http-loopback", None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    tls_context: ssl.SSLContext | None = None
    mutual: bool = False

    def finish_request(self, request, client_address):
        if self.tls_context is None:
            return super().finish_request(request, client_address)
        request.settimeout(HANDSHAKE_SECONDS)       # the handshake runs here, in the connection's own thread, and is bounded
        try:
            secured = self.tls_context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            if self.mutual:                          # with client certificates a failed handshake IS an authentication failure
                audit_log.warning("audit event=operator.auth_failure actor=- action=tls_handshake instance=- outcome=denied status=0 caller=%s",
                                  _SAFE_CALLER.sub("?", client_address[0]))
            return
        try:
            self.RequestHandlerClass(secured, client_address, self)
        finally:
            try:
                secured.close()
            except OSError:
                pass

    def handle_error(self, request, client_address):     # the default prints a traceback to stderr: log the type only
        log.warning("operator connection error (%s)", type(sys.exc_info()[1]).__name__)


def make_handler(service, token: str, limiter: FailureLimiter | None = None, discovery_token: str = ""):
    expected = token.encode("utf-8")
    expected_discovery = discovery_token.encode("utf-8")      # empty = discovery disabled: nobody can authenticate with it
    limiter = limiter or FailureLimiter()

    class Handler(BaseHTTPRequestHandler):
        server_version = "AnzmaConnectorRuntime/1.0"
        sys_version = ""       # no Python version in the Server header
        timeout = 10
        _route = "unknown"
        _status = 0
        _retry_after = 0
        _role = ACTOR
        _body = b""

        def log_message(self, fmt, *args):   # the library's own request line is not used: see _json (route label and status only)
            return

        def _json(self, status: int, value: Any) -> None:
            body = json.dumps(value, separators=(",", ":")).encode("utf-8")
            if len(body) > REPLY_CAP_BYTES:          # only a discovery snapshot can be this large: refused whole, never cut
                status, body = 413, json.dumps({"detail": {"code": "DISCOVERY_TOO_LARGE", "message": DiscoveryError("DISCOVERY_TOO_LARGE").message}}).encode()
            self._status = status
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if status == 429:
                self.send_header("Retry-After", str(self._retry_after))
            self.end_headers()
            self.wfile.write(body)
            log.info("operator %s %s -> %d", self.command, self._route, status)      # a route LABEL, never the raw path

        def _error(self, status: int, code: str, message: str) -> None:
            self._json(status, {"detail": {"code": code, "message": message}})

        def _audit(self, event: str, action: str, instance: str = "-") -> None:
            caller = _SAFE_CALLER.sub("?", str(self.client_address[0]))
            actor = self._role if event in ("operator.action", "operator.discover") else "-"
            audit_log.info("audit event=%s actor=%s action=%s instance=%s outcome=%s status=%d caller=%s", event, actor, action, instance,
                           "busy" if self._status == 503 and self._route == "action:connection-test-candidate" else _OUTCOME.get(self._status, "error"),
                           self._status, caller)

        def _authorised(self) -> bool:
            address = str(self.client_address[0])
            self._retry_after = limiter.retry_after(address)
            if self._retry_after:                      # locked out: the credential is not even compared
                return False
            header = self.headers.get("Authorization", "")
            supplied = header[7:].encode("utf-8", "replace") if header.startswith("Bearer ") else b""
            is_operator = hmac.compare_digest(supplied, expected)                # both compared on every request, no early exit
            is_discovery = hmac.compare_digest(supplied, expected_discovery) and bool(expected_discovery)
            if is_operator or is_discovery:
                self._role = ACTOR if is_operator else DISCOVERY_ACTOR
                return True
            limiter.record_failure(address)
            return False

        def _forbid(self) -> None:         # an authenticated discovery token on any route but discover: not a wrong-token failure
            self._error(403, "TOKEN_SCOPE_DENIED", "This credential is not valid for this route.")
            self._audit("operator.auth_failure", self._route.split(":")[0])

        def _deny(self) -> None:
            if self._retry_after:
                self._error(429, "OPERATOR_AUTH_RATE_LIMITED", "Too many failed attempts; try again later.")
            else:
                self._error(401, "OPERATOR_AUTH_INVALID", "Service credential missing or invalid.")
            self._audit("operator.auth_failure", self._route.split(":")[0])

        def _drain(self, reply: bool = True) -> bool:
            """Read the (small) body. A bad length is answered 411/413 only when ``reply``: a request that is already refused gets ONE response."""
            length = self.headers.get("Content-Length", "0") or "0"
            if not re.fullmatch(r"[0-9]{1,9}", length):
                reply and self._error(411, "LENGTH_REQUIRED", "A valid Content-Length header is required.")
                return False
            if int(length) > MAX_BODY_BYTES:
                reply and self._error(413, "REQUEST_TOO_LARGE", "No request body is expected.")
                return False
            self._body = self.rfile.read(int(length))
            return True

        def do_GET(self):
            if self.path == "/livez":
                self._route = "livez"
                return self._json(200, {"status": "ok", "started_at": service.started_at()})   # the process start only: Core restarts discovery after it
            match = _INSTANCE_PATH.fullmatch(self.path)
            self._route = "instances" if self.path == "/v1/instances" else "instance" if match and match.group(2) is None else "unknown"
            if not self._authorised():
                return self._deny()
            if self._role == DISCOVERY_ACTOR:
                return self._forbid()
            if self._route == "instances":
                return self._json(200, service.snapshot())
            if self._route == "instance" and INSTANCE_ID.fullmatch(match.group(1)):
                found = service.instance_snapshot(match.group(1))
                return self._json(200, found) if found else self._error(404, "INSTANCE_NOT_FOUND", "No such instance.")
            self._error(404, "NOT_FOUND", "Not found.")

        def _discover(self, instance: str) -> None:
            try:
                if not discovery_token:
                    raise DiscoveryError("DISCOVERY_DISABLED")
                if not self._drain():
                    return
                if self._body not in (b"", b"{}"):
                    return self._error(422, "REQUEST_INVALID", "The request takes no parameters.")
                self._json(200, {"snapshot": service.discover(instance)})
            except KeyError:
                self._error(404, "INSTANCE_NOT_FOUND", "No such instance.")
            except DiscoveryError as exc:
                self._retry_after = exc.retry_after
                self._error(exc.status, exc.code, exc.message)
            except Exception as exc:           # noqa: BLE001 - the type only: exception text could carry vendor text
                log.error("operator discovery failed unexpectedly (%s)", type(exc).__name__)
                self._error(500, "RUNTIME_ERROR", "The runtime failed to perform the action.")

        def _read_json(self) -> dict | None:
            length = self.headers.get("Content-Length", "") or ""
            if not re.fullmatch(r"[0-9]{1,9}", length):
                self._error(411, "LENGTH_REQUIRED", "A valid Content-Length header is required.")
                return None
            if int(length) > MAX_TEST_BODY_BYTES:
                self._error(413, "REQUEST_TOO_LARGE", "The request body exceeds the size limit.")
                return None
            raw = self.rfile.read(int(length))
            try:
                value = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                value = None
            if not isinstance(value, dict) or set(value) != {"adapter_id", "settings", "secrets"}:
                self._error(422, "REQUEST_INVALID", "The body must be an object with adapter_id, settings and secrets.")
                return None
            return value

        def _connection_test(self) -> None:
            self._route = "action:connection-test-candidate"
            if not self._authorised():
                self._drain()
                return self._deny()
            if self._role == DISCOVERY_ACTOR:      # dispatched before do_POST's role check, so it is repeated here
                self._drain(False)
                return self._forbid()
            try:
                body = self._read_json()
                if body is None:
                    return
                tester = getattr(service, "connection_tester", None)
                if tester is None:
                    return self._error(503, "TESTER_UNAVAILABLE", "This runtime cannot run connection tests.")
                from .connection_test import BusyError
                try:
                    self._json(200, tester.run(body["adapter_id"], body["settings"], body["secrets"]))
                except BusyError:
                    self._error(503, "RUNTIME_BUSY", "The runtime is busy with other connection tests; try again shortly.")
                except Exception as exc:    # noqa: BLE001 - the type only
                    log.error("connection test failed unexpectedly (%s)", type(exc).__name__)
                    self._error(500, "RUNTIME_ERROR", "The runtime failed to perform the test.")
            finally:
                if self._status not in (401, 429):
                    self._audit("operator.action", "connection-test-candidate")

        def do_POST(self):
            if self.path == CONNECTION_TEST_PATH:
                return self._connection_test()
            match = _INSTANCE_PATH.fullmatch(self.path)
            known = bool(match and INSTANCE_ID.fullmatch(match.group(1)))
            discover = known and match.group(2) == "discover"       # matched before the action check; "discover" is deliberately not in ACTIONS
            valid = known and match.group(2) in ACTIONS
            action, instance = (match.group(2), match.group(1)) if valid or discover else ("unknown", "-")
            self._route = "discover" if discover else f"action:{action}"
            allowed = self._authorised()        # authentication first: the one response is the 401 / 429, whatever the length or body
            if not allowed or (self._role == DISCOVERY_ACTOR and not discover):
                self._drain(False)
                return self._deny() if not allowed else self._forbid()
            try:
                if discover:
                    return self._discover(instance)
                if not valid:
                    self._drain(False)
                    return self._error(404, "NOT_FOUND", "Not found.")
                if not self._drain():
                    return
                try:
                    self._json(200, service.action(instance, action))
                except KeyError:
                    self._error(404, "INSTANCE_NOT_FOUND", "No such instance.")
                except ConfigurationError:
                    self._error(409, "INSTANCE_NOT_READY", "The instance could not be initialised; see its status.")
                except ConnectionError:
                    self._error(502, "CONNECTION_TEST_FAILED", "The connection test failed; see the instance status.")
                except RuntimeError as exc:    # the lifecycle's own fixed sentences: they carry no value from outside
                    self._error(409, "CONFLICT", str(exc)[:200])
                except Exception as exc:       # noqa: BLE001 - the type only: exception text could carry something sensitive
                    log.error("operator action failed unexpectedly (%s)", type(exc).__name__)
                    self._error(500, "RUNTIME_ERROR", "The runtime failed to perform the action.")
            finally:
                if discover:
                    self._audit("operator.discover", "walk", instance)
                else:
                    self._audit("operator.action", action, instance)

        def _other(self):     # no write verbs exist on this surface: authenticated callers get 405, everyone else 401
            self._route = "unknown"
            allowed = self._authorised()
            self._drain(False)
            if not allowed:
                return self._deny()
            if self._role == DISCOVERY_ACTOR:
                return self._forbid()
            self._error(405, "METHOD_NOT_ALLOWED", "Method not allowed.")
            self._audit("operator.action", "unknown")

        do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _other

    return Handler


class OperatorServer:
    def __init__(self, service, token: str, bind: str, port: int, context: ssl.SSLContext | None = None, discovery_token: str = ""):
        self._httpd = _Server((bind, port), make_handler(service, token, discovery_token=discovery_token))
        self._httpd.tls_context = context
        self._httpd.mutual = bool(context and context.verify_mode == ssl.CERT_REQUIRED)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="anzma-operator", daemon=True)

    @property
    def port(self) -> int:
        return self._httpd.server_port

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
