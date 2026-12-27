"""The staged connection test: one bounded, read-only check of a CANDIDATE connection, run by the runtime with the registered adapter.

This is not a second execution engine. The adapter's own registration builds its own connector and the adapter's own
``test_connection()`` does the authentication and protocol work; this module only adds what is common to every adapter and must happen
BEFORE the adapter is asked anything: the destination policy (SSRF), DNS, TCP and TLS, and then it classifies the adapter's answer.

Stages (a stage that was not tested is ``not_applicable`` or ``not_run``, never invented as passed):
``configuration`` -> ``destination`` -> ``dns`` -> ``tcp`` -> ``tls`` -> ``authentication`` -> ``protocol`` -> ``read_service``.
``read_authorization`` is never tested here (no adapter proves read permission on data with one call) and is listed in ``not_tested``.

Safety:
  * Destinations must be on the operator's allow-list (``ANZMA_CONNECTOR_ALLOWED_HOSTS``: host names, IPs or CIDRs). Loopback, link-local
    (cloud metadata), unspecified, multicast and reserved addresses are refused even when listed (loopback only with the development flag).
  * One probe per call: no retries, a hard overall deadline, a concurrency cap, and settings limited to what a connection needs.
  * Secrets arrive in memory for this call only, are never logged or returned, and error text from the vendor is never relayed: every
    message here is fixed text. Technical details hold only the host, port, address, protocol version and fixed reason codes.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from .config import ConfigurationError, InstanceConfig, validate_instance_config
from .registry import ConnectorRegistry, NetworkTarget, RegistryError

log = logging.getLogger("anzma.connectors.runtime")

STAGES = ("configuration", "destination", "dns", "tcp", "tls", "authentication", "protocol", "read_service")
NOT_TESTED = ("read_authorization",)
CA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
HOST_CHARS = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?")
CONNECT_TIMEOUT = 5.0
TLS_TIMEOUT = 8.0
PROBE_DEADLINE = 25.0
MAX_CONCURRENT = 2
MAX_SECRET_CHARS = 4096
MAX_SETTINGS = 32

# The adapter's own error codes (each adapter has its own vocabulary) mapped to what the operator needs to know.
_AUTH = {"AUTHENTICATION", "AUTHENTICATION_FAILED"}
_AUTHZ = {"AUTHORIZATION"}
_TIMEOUT = {"TIMEOUT"}
_UNSUPPORTED = {"UNSUPPORTED_CAPABILITY"}
_PROTOCOL = {"PROTOCOL", "INVALID_SOURCE_DATA"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


@dataclass
class Stage:
    id: str
    status: str                       # passed | warning | failed | not_applicable | not_run
    message: str
    category: str | None = None       # configuration | policy | network | tls | authentication | authorization | protocol | timeout | unsupported | internal
    code: str | None = None
    hint: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    started_at: str | None = None
    duration_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "message": self.message, "category": self.category, "code": self.code,
                "hint": self.hint, "details": self.details, "started_at": self.started_at, "duration_ms": self.duration_ms}


class _Timer:
    def __init__(self):
        self.started = _now()
        self._t = time.monotonic()

    def done(self) -> tuple[str, int]:
        return _iso(self.started), max(0, int((time.monotonic() - self._t) * 1000))


class PolicyError(Exception):
    def __init__(self, code: str, message: str, hint: str):
        super().__init__(code)
        self.code, self.message, self.hint = code, message, hint


class DestinationPolicy:
    """Allow-list plus hard denials. ``allowed`` entries: a host name, an IP address or a CIDR. Empty list = every destination refused."""

    def __init__(self, allowed: Sequence[str] = (), *, allow_loopback: bool = False,
                 resolver: Callable[[str, int], list[str]] | None = None):
        self._names: set[str] = set()
        self._nets: list[ipaddress._BaseNetwork] = []
        for raw in allowed:
            item = raw.strip().lower()
            if not item:
                continue
            try:
                self._nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                self._names.add(item)
        self._allow_loopback = allow_loopback
        self._resolver = resolver or _system_resolver

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "DestinationPolicy":
        env = os.environ if environ is None else environ
        allowed = [h for h in env.get("ANZMA_CONNECTOR_ALLOWED_HOSTS", "").split(",") if h.strip()]
        return cls(allowed, allow_loopback=env.get("ANZMA_CONNECTOR_ALLOW_LOOPBACK", "").strip().lower() in ("1", "true"))

    def resolve(self, host: str, port: int) -> list[str]:
        """The checked addresses for ``host``. Raises PolicyError (nothing is contacted by this call except one DNS lookup)."""
        if not isinstance(host, str) or not HOST_CHARS.fullmatch(host) or not 1 <= port <= 65535:
            raise PolicyError("DESTINATION_INVALID", "The host name or port is not valid.",
                              "Enter a host name or IP address without a scheme, path or spaces, and a port from 1 to 65535.")
        name = host.lower()
        try:
            literal = ipaddress.ip_address(name)
        except ValueError:
            literal = None
        listed_by_name = name in self._names
        if literal is None and not listed_by_name and not self._nets:
            raise self._not_allowed()
        try:
            addresses = [str(literal)] if literal else self._resolver(name, port)
        except OSError:
            raise PolicyError("DNS_FAILED", "The host name could not be resolved.",
                              "Check the spelling, the DNS server the connector runtime uses, or enter the IP address instead.") from None
        if not addresses:
            raise PolicyError("DNS_FAILED", "The host name did not resolve to an address.", "Check the host name or enter the IP address.")
        checked = []
        for text in addresses:
            ip = ipaddress.ip_address(text)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if (ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved or (ip.is_loopback and not self._allow_loopback)
                    or str(ip) == "255.255.255.255"):
                raise PolicyError("DESTINATION_FORBIDDEN", "This address can never be used for a building system connection.",
                                  "Loopback, link-local, multicast and reserved addresses are always refused. Use the building system's own address.")
            if not (listed_by_name or any(ip in net for net in self._nets)):
                raise self._not_allowed()
            checked.append(str(ip))
        return checked

    @staticmethod
    def _not_allowed() -> PolicyError:
        return PolicyError("DESTINATION_NOT_ALLOWED", "This host is not on the list of approved connection destinations.",
                           "Ask the system administrator to add the host, IP address or network to ANZMA_CONNECTOR_ALLOWED_HOSTS on the connector runtime.")


def _system_resolver(host: str, port: int) -> list[str]:
    return sorted({info[4][0].split("%")[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})


class ConnectionTester:
    def __init__(self, registry: ConnectorRegistry, policy: DestinationPolicy, *, ca_dir: str = "/etc/anzma-runtime/ca",
                 tcp_connect: Callable[..., Any] | None = None, tls_handshake: Callable[..., dict[str, Any]] | None = None,
                 deadline: float = PROBE_DEADLINE):
        self._registry, self._policy, self._ca_dir = registry, policy, ca_dir
        self._tcp = tcp_connect or _tcp_connect
        self._tls = tls_handshake or _tls_handshake
        self._deadline = deadline
        self._slots = threading.BoundedSemaphore(MAX_CONCURRENT)

    # ------------------------------------------------------------------------------------------------ public
    def run(self, adapter_id: Any, settings: Any, secrets: Any) -> dict[str, Any]:
        """Always returns the result document (never raises for a problem with the candidate). ``BusyError`` only when all slots are used."""
        if not self._slots.acquire(blocking=False):
            raise BusyError()
        started = _now()
        t0 = time.monotonic()
        try:
            stages, outcome = self._run(adapter_id, settings, secrets)
        except Exception as exc:    # noqa: BLE001 - the type only: the text could carry a credential or a host
            log.error("connection test failed unexpectedly (%s)", type(exc).__name__)
            stages = [Stage("configuration", "failed", "The test could not be completed.", "internal", "TEST_ERROR",
                            "Try again. If it keeps failing, ask the system administrator to check the connector runtime log.")]
            outcome = {"category": "internal", "code": "TEST_ERROR"}
        finally:
            self._slots.release()
        by_id = {s.id: s for s in stages}
        ordered = [by_id[i] if i in by_id else Stage(i, "not_run", "Not run because an earlier stage did not pass.") for i in STAGES]
        failed = next((s for s in ordered if s.status == "failed"), None)
        warnings = [s.id for s in ordered if s.status == "warning"]
        return {"adapter_id": adapter_id if isinstance(adapter_id, str) else None, "started_at": _iso(started),
                "duration_ms": int((time.monotonic() - t0) * 1000), "ok": failed is None,
                "category": None if failed is None else (failed.category or outcome.get("category")),
                "code": None if failed is None else (failed.code or outcome.get("code")),
                "failed_stage": failed.id if failed else None, "warnings": warnings,
                "stages": [s.as_dict() for s in ordered], "not_tested": list(NOT_TESTED)}

    # ------------------------------------------------------------------------------------------------ flow
    def _run(self, adapter_id: Any, settings: Any, secrets: Any) -> tuple[list[Stage], dict[str, Any]]:
        stages: list[Stage] = []
        timer = _Timer()
        problem = self._validate(adapter_id, settings, secrets)
        if isinstance(problem, Stage):
            problem.started_at, problem.duration_ms = timer.done()
            return [problem], {}
        registration, settings = problem
        started, ms = timer.done()
        stages.append(Stage("configuration", "passed", "The configuration is valid for this connector.", started_at=started, duration_ms=ms))
        probe = registration.probe
        if probe is None:
            stages.append(Stage("destination", "failed", "This connector cannot be tested from the connection screen.", "unsupported",
                                "TEST_NOT_SUPPORTED", "Use the connector's own commissioning tools, or ask the vendor integration team."))
            return stages, {}
        try:
            targets = probe.targets(settings)
        except (KeyError, TypeError, ValueError):
            stages.append(Stage("destination", "failed", "The network destination could not be determined from the settings.", "configuration",
                                "TARGET_INVALID", "Check the address fields."))
            return stages, {}
        # 2-3 destination policy and DNS (one lookup per target; refused before anything is contacted)
        timer = _Timer()
        resolved: list[tuple[NetworkTarget, list[str]]] = []
        for target in targets:
            try:
                resolved.append((target, self._policy.resolve(target.host, target.port)))
            except PolicyError as exc:
                stage_id = "dns" if exc.code == "DNS_FAILED" else "destination"
                if stage_id == "dns":
                    stages.append(Stage("destination", "passed", "The host is on the approved destination list.",
                                        details={"host": target.host, "port": target.port}))
                started, ms = timer.done()
                stages.append(Stage(stage_id, "failed", exc.message, "policy" if stage_id == "destination" else "network", exc.code, exc.hint,
                                    {"host": target.host, "port": target.port}, started, ms))
                return stages, {}
        started, ms = timer.done()
        stages.append(Stage("destination", "passed", "The host is on the approved destination list.", details={"targets": len(targets)},
                            started_at=started, duration_ms=ms))
        first_target, first_addresses = resolved[0]
        stages.append(Stage("dns", "passed", "The host name resolved." if not _is_ip(first_target.host) else "The address was used as entered.",
                            details={"host": first_target.host, "addresses": first_addresses[:4]}, started_at=started, duration_ms=ms))
        # 4 TCP and 5 TLS (only for TCP targets; BACnet/IP is UDP: there is no connection to open)
        if first_target.transport == "udp":
            stages.append(Stage("tcp", "not_applicable", "This protocol uses UDP: there is no connection to open before the protocol exchange."))
            stages.append(Stage("tls", "not_applicable", "This protocol has no TLS layer."))
        else:
            tcp_stage = self._tcp_stage(first_target, first_addresses)
            stages.append(tcp_stage)
            if tcp_stage.status == "failed":
                return stages, {}
            tls_stage = self._tls_stage(first_target, first_addresses)
            stages.append(tls_stage)
            if tls_stage.status == "failed":
                return stages, {}
        # 6-8 the adapter's own check, bounded
        adapter_stages = self._adapter_stages(registration, probe, settings, secrets)
        if not probe.uses_credentials and not any(s.id == "authentication" for s in adapter_stages):
            stages.append(Stage("authentication", "not_applicable", "This protocol has no credentials."))
        stages.extend(adapter_stages)
        return stages, {}

    # ------------------------------------------------------------------------------------------------ stage 1
    def _validate(self, adapter_id: Any, settings: Any, secrets: Any):
        def bad(code: str, message: str, hint: str, category: str = "configuration") -> Stage:
            return Stage("configuration", "failed", message, category, code, hint)
        if not isinstance(adapter_id, str) or not isinstance(settings, Mapping) or not isinstance(secrets, Mapping):
            return bad("REQUEST_INVALID", "The test request is malformed.", "Reload the page and try again.")
        if len(settings) > MAX_SETTINGS or len(secrets) > 8:
            return bad("REQUEST_INVALID", "The test request is too large.", "Remove unused fields.")
        try:
            registration = self._registry.get(adapter_id)
        except RegistryError:
            return bad("CONNECTOR_UNAVAILABLE", "This connector is not available in the connector runtime.",
                       "Ask the system administrator to check that the connector runtime includes it.", "unsupported")
        for name, value in secrets.items():
            if not isinstance(value, str) or not value or len(value) > MAX_SECRET_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in value):
                return bad("CREDENTIAL_INVALID", f"The value for '{name}' is empty, too long or contains control characters.",
                           "Enter the credential again.")
        prepared = dict(settings)
        ca = prepared.get("ca_file")
        if ca is not None:
            if not isinstance(ca, str) or not CA_NAME.fullmatch(ca) or ".." in ca:
                return bad("CA_REFERENCE_INVALID", "The CA certificate reference must be a plain file name.",
                           "Use only the file name of a certificate in the runtime's CA folder, for example my-site-root-ca.pem.", "tls")
            prepared["ca_file"] = os.path.join(self._ca_dir, ca)
        try:
            validate_instance_config(InstanceConfig("connection-test", adapter_id, prepared, {k: "ref" for k in secrets}), registration)
        except ConfigurationError as exc:
            return bad("SETTINGS_INVALID", f"The configuration is not valid: {str(exc)[:200]}",
                       "Correct the highlighted field and try again.")      # ConfigurationError names fields, never values
        return registration, prepared

    # ------------------------------------------------------------------------------------------------ stages 4-5
    def _tcp_stage(self, target: NetworkTarget, addresses: list[str]) -> Stage:
        timer = _Timer()
        detail = {"host": target.host, "port": target.port, "address": addresses[0]}
        try:
            self._tcp(addresses[0], target.port, CONNECT_TIMEOUT)
        except TimeoutError:
            return self._failed("tcp", "The connection attempt timed out.", "timeout", "TCP_TIMEOUT",
                                "Check the address and port, that the building system is switched on, and that no firewall blocks the connector runtime.",
                                detail, timer)
        except ConnectionRefusedError:
            return self._failed("tcp", "The host refused the connection.", "network", "TCP_REFUSED",
                                "The host is reachable but nothing is listening on this port. Check the port number and that the service is running.",
                                detail, timer)
        except OSError:
            return self._failed("tcp", "The host could not be reached.", "network", "TCP_UNREACHABLE",
                                "Check the address, the network route between the connector runtime and the host, and firewall rules.", detail, timer)
        started, ms = timer.done()
        return Stage("tcp", "passed", "A network connection to the port was opened.", details=detail, started_at=started, duration_ms=ms)

    def _tls_stage(self, target: NetworkTarget, addresses: list[str]) -> Stage:
        timer = _Timer()
        detail: dict[str, Any] = {"host": target.host, "port": target.port}
        if not target.tls:
            started, ms = timer.done()
            return Stage("tls", "warning", "This connection is not encrypted.", None, "TLS_NOT_USED",
                         "Credentials and data cross the network in clear text. Use TLS unless this is a trusted, isolated site network.",
                         detail, started, ms)
        if target.ca_file is not None and not os.path.isfile(target.ca_file):
            return self._failed("tls", "The CA certificate file was not found in the connector runtime.", "tls", "CA_FILE_NOT_FOUND",
                                "Ask the system administrator to place the PEM file in the runtime's CA folder, then enter its file name exactly.",
                                detail, timer)
        try:
            info = self._tls(addresses[0], target.port, target.host, target.ca_file, target.verify, TLS_TIMEOUT)
        except ssl.SSLCertVerificationError as exc:
            code, message, hint = _tls_reason(exc)
            return self._failed("tls", message, "tls", code, hint, detail, timer)
        except TimeoutError:
            return self._failed("tls", "The secure handshake timed out.", "timeout", "TLS_TIMEOUT",
                                "The port answered but did not complete TLS. Check that this port really serves HTTPS/TLS.", detail, timer)
        except (ssl.SSLError, OSError):
            return self._failed("tls", "The secure handshake failed.", "tls", "TLS_HANDSHAKE_FAILED",
                                "The service did not accept a TLS connection. Check the port and that the service has HTTPS/TLS enabled.", detail, timer)
        started, ms = timer.done()
        detail.update({k: v for k, v in info.items() if k in ("tls_version",)})
        if not target.verify:
            return Stage("tls", "warning", "The secure channel works but the certificate was NOT verified.", None, "TLS_VERIFICATION_OFF",
                         "Certificate verification is turned off, so the server's identity is not checked. Install the CA certificate and turn verification on.",
                         detail, started, ms)
        return Stage("tls", "passed", "The certificate was verified and the secure channel is established.", details=detail,
                     started_at=started, duration_ms=ms)

    @staticmethod
    def _failed(stage: str, message: str, category: str, code: str, hint: str, details: dict[str, Any], timer: _Timer) -> Stage:
        started, ms = timer.done()
        return Stage(stage, "failed", message, category, code, hint, details, started, ms)

    # ------------------------------------------------------------------------------------------------ stages 6-8
    def _adapter_stages(self, registration, probe, settings: Mapping[str, Any], secrets: Mapping[str, str]) -> list[Stage]:
        timer = _Timer()
        holder: dict[str, Any] = {}

        def work() -> None:
            connector = None
            try:
                bounded = probe.bounded(settings)
                connector = (registration.build(bounded, dict(secrets), instance_id="connection-test") if registration.instance_aware
                             else registration.build(bounded, dict(secrets)))
                holder["result"] = connector.test_connection()
            except Exception as exc:    # noqa: BLE001 - classified by type only; the text may hold a host or credential
                holder["error"] = type(exc).__name__
            finally:
                close = getattr(connector, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:    # noqa: BLE001
                        pass

        thread = threading.Thread(target=work, name="anzma-connection-test", daemon=True)
        thread.start()
        thread.join(self._deadline)
        started, ms = timer.done()
        label = probe.service_label
        out: list[Stage] = []
        if thread.is_alive():
            out.append(Stage("protocol" if not probe.uses_credentials else "authentication", "failed",
                             "The service did not finish answering within the time limit.", "timeout", "PROBE_DEADLINE",
                             "The host accepts connections but the service is not responding. Try again later or check its load.",
                             started_at=started, duration_ms=ms))
            return out
        if "error" in holder:
            out.append(Stage("protocol", "failed", "The connector could not complete the check.", "protocol", "CONNECTOR_ERROR",
                             "Check the settings. If they are correct, ask the system administrator to check the connector runtime log.",
                             {"error_type": holder["error"]}, started, ms))
            return out
        result = holder["result"]
        code = str(result.error_code or "").upper() if not result.ok else ""
        if result.ok:
            if probe.uses_credentials:
                out.append(Stage("authentication", "passed", "The credentials were accepted.", started_at=started, duration_ms=ms))
            else:
                out.append(Stage("authentication", "not_applicable", "This protocol has no credentials."))
            out.append(Stage("protocol", "passed", "The service answered correctly over the protocol.", details={"latency_ms": result.latency_ms},
                             started_at=started, duration_ms=ms))
            out.append(Stage("read_service", "passed", f"The read-only check succeeded: {label}.", started_at=started, duration_ms=ms))
            return out
        if code in _AUTH:
            out.append(Stage("authentication", "failed", "The service rejected the username or password.", "authentication", "AUTH_REJECTED",
                             "Check the user name and password. Repeated failed attempts can lock the account, so Anzma will not retry until you save changed credentials.",
                             started_at=started, duration_ms=ms))
        elif code in _AUTHZ:
            out.append(Stage("authentication", "passed", "The credentials were accepted.", started_at=started, duration_ms=ms)
                       if probe.uses_credentials else Stage("authentication", "not_applicable", "This protocol has no credentials."))
            out.append(Stage("read_service", "failed", "The account is not allowed to run the read-only check.", "authorization", "NOT_AUTHORIZED",
                             "Ask the building system administrator to give this account read access to the service.", started_at=started, duration_ms=ms))
        elif code in _TIMEOUT:
            out.append(Stage("protocol", "failed", "The service did not answer in time.", "timeout", "PROTOCOL_TIMEOUT",
                             "The connection opened but no answer came. Check that the right service is on this port and that it is not overloaded.",
                             started_at=started, duration_ms=ms))
        elif code in _UNSUPPORTED:
            out.append(Stage("protocol", "failed", "The service does not support the operation needed for the check.", "unsupported", "UNSUPPORTED_OPERATION",
                             "Check the product version and that the data-exchange service is enabled.", started_at=started, duration_ms=ms))
        elif code in _PROTOCOL:
            out.append(Stage("protocol", "failed", "The service answered, but not in the expected protocol format.", "protocol", "PROTOCOL_MISMATCH",
                             "Check that the port belongs to this kind of service and its version.", started_at=started, duration_ms=ms))
        else:
            out.append(Stage("protocol", "failed", "The service could not be reached or did not answer as expected.", "protocol", "PROTOCOL_FAILED",
                             "Check the service and port, then try again.", started_at=started, duration_ms=ms))
        return out


class BusyError(Exception):
    """Every probe slot is in use."""


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _tls_reason(exc: ssl.SSLCertVerificationError) -> tuple[str, str, str]:
    reason = str(getattr(exc, "verify_message", "") or "").lower()
    if "hostname" in reason or "ip address mismatch" in reason:
        return ("TLS_HOSTNAME_MISMATCH", "The certificate was issued for a different host name or address.",
                "Connect with the name or address in the certificate, or have the building system administrator issue a certificate that includes this one.")
    if "expired" in reason or "not yet valid" in reason:
        return ("TLS_CERT_EXPIRED", "The certificate has expired or is not valid yet.",
                "Renew the certificate on the building system, and check that the clock on the connector runtime host is correct.")
    if "self-signed" in reason or "self signed" in reason or "unable to get local issuer" in reason or "unable to get issuer" in reason:
        return ("TLS_UNKNOWN_CA", "The certificate was not issued by a trusted certificate authority.",
                "Provide the CA certificate that signed the building system's certificate (CA certificate reference). Do not turn verification off.")
    return ("TLS_CERT_INVALID", "The certificate could not be verified.",
            "Check the certificate chain on the building system and the CA certificate reference.")


def _tcp_connect(address: str, port: int, timeout: float) -> None:
    with socket.create_connection((address, port), timeout=timeout):
        return None


def _tls_handshake(address: str, port: int, server_name: str, ca_file: str | None, verify: bool, timeout: float) -> dict[str, Any]:
    context = ssl.create_default_context(cafile=ca_file) if verify else ssl._create_unverified_context()    # noqa: SLF001 - explicit, reported as a warning
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection((address, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=server_name) as tls:
            return {"tls_version": tls.version()}
