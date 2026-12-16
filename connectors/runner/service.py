"""Connector runner: a small authenticated HTTP service that probes a vendor endpoint for Core.

Read-only toward vendors (the only vendor call is ReferenceRESTConnector.test_connection, a GET
probe). Imports nothing from ``app/``. The bearer token lives only in local variables of one
request: it is never logged, stored or echoed.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from urllib.parse import urlsplit

from connectors.reference_rest.connector import ReferenceRESTConnector

log = logging.getLogger("anzma.connectors.runner")

MAX_BODY_BYTES = 8192
CONNECTOR_ID = ReferenceRESTConnector.manifest.id   # from the manifest (was a literal); the runner still serves only this connector
SECRET_HEADER = "X-Anzma-Runner-Secret"
MIN_SECRET_LENGTH = 16
PROBE_DEADLINE_SECONDS = 10.0
PROBE_TIMEOUT_SECONDS = 8.0  # one attempt, no retries; a watchdog cuts the socket at this wall-clock limit (DNS lookup is not covered)
_FIELDS = {"connector_id": 80, "endpoint_url": 512, "bearer_token": 4096}


class RunnerConfigError(RuntimeError):
    pass


def normalize_origin(value: str) -> str | None:
    """Canonical scheme://host[:port] for a bare origin, or None when it is not one (same rules as the Core setup check)."""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.path not in {"", "/"} or parsed.query or parsed.fragment or
                parsed.netloc.endswith(":") or any(ord(c) < 32 or ord(c) == 127 for c in value)):
            return None
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            return None
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        origin = f"{parsed.scheme.lower()}://{host}"
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            origin += f":{port}"
        return origin
    except ValueError:
        return None


def _embedded_v4(ip):
    """The IPv4 address hidden in an IPv6 form (mapped, compatible ::/96, 6to4, NAT64), else None."""
    if ip.version != 6:
        return None
    if ip.ipv4_mapped:
        return ip.ipv4_mapped
    if ip.sixtofour:
        return ip.sixtofour
    value = int(ip)
    if value >> 32 == 0 or ipaddress.ip_address(value >> 32 << 32) == ipaddress.ip_address("64:ff9b::"):
        return ipaddress.IPv4Address(value & 0xFFFFFFFF)
    return None


def peer_blocked(address: str, strict: bool = True) -> bool:
    """True for addresses the runner must not contact.

    strict: also loopback, private, CGNAT, reserved (hosts in ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS use strict=False).
    Link-local (including the metadata address), unspecified and multicast are always blocked.
    """
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return True
    inner = _embedded_v4(ip)
    if inner is not None and peer_blocked(str(inner), strict):
        return True
    return ip.is_link_local or ip.is_unspecified or ip.is_multicast or (strict and not ip.is_global)


def _origins(raw: str) -> frozenset[str]:
    return frozenset(o for o in (normalize_origin(i.strip()) for i in raw.split(",") if i.strip()) if o)


class RunnerConfig:
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        self.secret = env.get("ANZMA_RUNNER_SECRET", "")
        if len(self.secret) < MIN_SECRET_LENGTH or not self.secret.isascii():
            raise RunnerConfigError(
                f"ANZMA_RUNNER_SECRET must be set (ASCII, at least {MIN_SECRET_LENGTH} characters); refusing to serve.")
        self.bind = env.get("ANZMA_RUNNER_BIND", "127.0.0.1")
        try:
            self.port = int(env.get("ANZMA_RUNNER_PORT", "18112"))
        except ValueError:
            raise RunnerConfigError("ANZMA_RUNNER_PORT must be an integer.") from None
        try:
            probes = int(env.get("ANZMA_RUNNER_MAX_PROBES", "4"))
        except ValueError:
            probes = 0
        if not 1 <= probes <= 64:
            raise RunnerConfigError("ANZMA_RUNNER_MAX_PROBES must be an integer from 1 to 64.")
        self.probe_slots = threading.BoundedSemaphore(probes)
        # Hosts (names or IP literals) that may resolve to non-public addresses; empty by default.
        self.allow_private_hosts = frozenset(
            h.strip().lower() for h in env.get("ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS", "").split(",") if h.strip())
        self.allowed_origins = _origins(env.get("ANZMA_CONNECTOR_ALLOWED_ORIGINS", ""))
        self.allow_http_origins = _origins(env.get("ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS", ""))

    def __repr__(self):  # never show the secret
        return "RunnerConfig(...)"


class _Reject(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _approved_origin(config: RunnerConfig, endpoint: str) -> str:
    origin = normalize_origin(endpoint)
    if origin is None:
        raise _Reject(422, "ENDPOINT_INVALID", "Enter a valid HTTP(S) origin without a path or embedded credentials.")
    # An empty allow-list approves nothing: the list is mandatory (SSRF).
    if origin not in config.allowed_origins:
        raise _Reject(422, "ENDPOINT_NOT_APPROVED", "This endpoint is not approved by the system operator.")
    if origin.startswith("http://") and origin not in config.allow_http_origins:
        raise _Reject(422, "HTTPS_REQUIRED", "The system operator has not approved HTTP for this endpoint.")
    return origin


def _probe(config: RunnerConfig, origin: str, token: str):
    """Run the probe in a worker under a deadline and a concurrency cap.

    Returns a ConnectionTest, None (failed or deadline) or "blocked" (host resolves to a forbidden range).
    The slot is released only when the worker ends, so abandoned workers still count against the cap.
    """
    if not config.probe_slots.acquire(blocking=False):
        raise _Reject(503, "RUNNER_BUSY", "The connector service is busy; try again shortly.")
    holder: list = []

    def work():
        try:
            host = urlsplit(origin).hostname
            strict = host not in config.allow_private_hosts
            # Resolve once and refuse forbidden ranges; the connection re-checks the connected peer (rebinding).
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            if not infos or any(peer_blocked(i[4][0], strict) for i in infos):
                return holder.append("blocked")
            check = lambda addr: not peer_blocked(addr, strict)
            holder.append(ReferenceRESTConnector(origin, token, timeout=PROBE_TIMEOUT_SECONDS, retries=0,
                                                 peer_check=check).test_connection())
        except Exception as exc:  # noqa: BLE001 - type name only: exception text could carry the token
            log.error("probe failed unexpectedly (%s)", type(exc).__name__)
            log.debug("probe failure at %s", " > ".join(  # locations only: never the message, args or locals (token)
                f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)))
        finally:
            config.probe_slots.release()

    try:
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
    except RuntimeError:
        config.probe_slots.release()
        return None
    worker.join(PROBE_DEADLINE_SECONDS)
    return holder[0] if holder else None


def check_connection(config: RunnerConfig, body: bytes) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        data = None
    if (not isinstance(data, dict) or set(data) != set(_FIELDS) or
            any(not isinstance(data[k], str) or not 1 <= len(data[k]) <= n for k, n in _FIELDS.items())):
        raise _Reject(422, "REQUEST_INVALID", "Provide a connector ID, approved endpoint origin, and bearer credential.")
    if data["connector_id"] != CONNECTOR_ID:
        raise _Reject(422, "CONNECTOR_UNAVAILABLE", "Only the synthetic reference connector is available in this setup preview.")
    token = data["bearer_token"]
    if not token.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in token):
        raise _Reject(422, "CREDENTIAL_INVALID", "The credential is empty, too long, or contains unsupported characters.")
    origin = _approved_origin(config, data["endpoint_url"])
    started = monotonic()
    checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    result = _probe(config, origin, token)
    if result == "blocked":
        raise _Reject(422, "ENDPOINT_NOT_APPROVED", "This endpoint is not approved by the system operator.")
    ok = bool(result and result.ok)
    capabilities = list(result.capabilities) if result else list(ReferenceRESTConnector.manifest.capabilities)
    # Vendor/exception text is never relayed: fixed codes and messages only.
    return {"connector_id": CONNECTOR_ID, "ok": ok, "checked_at": checked_at,
            "latency_ms": max(0, int((monotonic() - started) * 1000)), "capabilities": capabilities,
            "error_code": None if ok else "CONNECTION_FAILED",
            "message": ("Connection check passed." if ok else
                        "The endpoint did not pass the reference history/read-access check.")}


def make_handler(config: RunnerConfig):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AnzmaConnectorRunner/1.0"
        timeout = 10  # slow-client bound on socket reads

        def do_GET(self):
            if self.path == "/health":
                return self._json(200, {"status": "ok", "connectors": [CONNECTOR_ID]})
            self._json(404, {"detail": {"code": "NOT_FOUND", "message": "Not found."}})

        def do_POST(self):
            if self.path != "/v1/test-connection":
                return self._json(404, {"detail": {"code": "NOT_FOUND", "message": "Not found."}})
            drained = False
            try:
                supplied = self.headers.get(SECRET_HEADER, "").encode("utf-8", "replace")
                if not hmac.compare_digest(supplied, config.secret.encode("utf-8")):
                    raise _Reject(401, "RUNNER_AUTH_INVALID", "Service credential missing or invalid.")
                length = self.headers.get("Content-Length", "")
                if not re.fullmatch(r"[0-9]{1,9}", length):
                    raise _Reject(411, "LENGTH_REQUIRED", "A Content-Length header is required.")
                if int(length) > MAX_BODY_BYTES:
                    raise _Reject(413, "REQUEST_TOO_LARGE", "Connection-check request exceeds the size limit.")
                body = self.rfile.read(int(length))
                drained = True
                self._json(200, check_connection(config, body))
            except _Reject as exc:
                self._drain(drained)
                self._json(exc.status, {"detail": {"code": exc.code, "message": exc.message}})
            except Exception as exc:  # noqa: BLE001 - type name only: exception text could carry the token
                log.error("test-connection failed unexpectedly (%s)", type(exc).__name__)
                self._json(500, {"detail": {"code": "RUNNER_ERROR", "message": "The connector service failed."}})

        def _drain(self, done: bool):
            """Read the (capped) unread body before replying, so an early reject is not turned into a connection reset."""
            declared = self.headers.get("Content-Length", "")
            if not done and re.fullmatch(r"[0-9]{1,9}", declared):
                try:
                    self.rfile.read(min(int(declared), MAX_BODY_BYTES))
                except OSError:
                    pass

        def _json(self, status: int, value: dict):
            log.info("%s -> %s", self.command, status)  # the path is not logged: it is attacker-controlled before auth
            body = json.dumps(value, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # request lines are logged by _json (no query, headers or body)
            pass

    return Handler


def make_server(config: RunnerConfig) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((config.bind, config.port), make_handler(config))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        config = RunnerConfig()
    except RunnerConfigError as exc:
        raise SystemExit(str(exc)) from None
    log.info("connector runner listening on %s:%s (%d approved origins)",
             config.bind, config.port, len(config.allowed_origins))
    make_server(config).serve_forever()
