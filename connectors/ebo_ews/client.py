"""EWS transport: the EwsClient protocol, its error types and the zeep-based implementation.

Read-only by construction: ``ZeepEwsClient._send`` is the ONLY function that puts a SOAP operation on the wire,
and it refuses every operation that is not in ``ALLOWED_OPERATIONS``. zeep and requests are imported lazily, so
importing this module needs neither and performs no network call.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
import warnings
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from urllib.parse import urlsplit
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

from connectors.sdk.errors import ErrorCategory

from .config import EboConfig
from .digest import DigestError, Sha256DigestAuth
from .ops_request import PHASE2_READ_OPERATIONS, OpsRequest

log = logging.getLogger(__name__)


@contextmanager
def _ignore_unverified_https():
    with warnings.catch_warnings():   # restores the filters on exit; NOT thread-safe: it briefly swaps the process-wide filter list, so two threads may restore each other's filters (only warning noise)
        warnings.filterwarnings("ignore", message="Unverified HTTPS request")
        yield


def same_origin(url: str, base_url: str) -> bool:
    """True only for an http(s) URL on the same scheme, host and port as ``base_url``: the WSDL and its imports may not leave the EBO host."""
    try:
        a, b = urlsplit(str(url)), urlsplit(base_url)
        port = {"http": 80, "https": 443}
        return (a.scheme in port and a.scheme == b.scheme and a.hostname is not None and a.hostname == b.hostname
                and (a.port or port[a.scheme]) == (b.port or port[b.scheme]))
    except ValueError:
        return False


def refuse_redirect(response: Any, *args: Any, **kwargs: Any) -> None:
    """Session response hook: a 3xx from the EBO host is never followed (the login would travel with it); only the status is reported."""
    status = getattr(response, "status_code", 0)
    if isinstance(status, int) and 300 <= status < 400:
        raise HttpStatusError(status)

def refuse_unauthorized(response: Any, *args: Any, **kwargs: Any) -> None:
    """Session response hook: a 401/403 that is still there after the Digest handshake is reported as such, whatever the body. Without it zeep
    turns a rejection that carries an HTML/XML body into a generic SOAP fault, the auth breaker would not trip, and every later run would send the
    credentials again (repeated bad logins lock EBO accounts). Runs after the Digest hook, so only the FINAL response is seen."""
    status = getattr(response, "status_code", 0)
    if status in (401, 403):
        raise HttpStatusError(status)


EWS_VERSION = "1.2"  # fixed in the XSD

# Phase 1 allowlist (the DEFAULT). GetValues, GetHistory and GetAlarmEvents (``PHASE2_READ_OPERATIONS``) are sent only by a
# client built with ``extra_operations`` naming them, and only once their WSDL request shape is verified (see below).
# GetAlarmHistory is not part of this phase.
ALLOWED_OPERATIONS = frozenset({"GetWebServiceInformation", "GetContainerItems", "GetItems", "GetEnums"})
# Operations whose request shape is built by ``wire.request_kwargs`` from the names read out of the saved lab WSDL
# (``wsdl-shape --wsdl-file``, DESIGN.md section 9). Removing a name closes the gate again, before any network call.
VERIFIED_PHASE2_SHAPES: frozenset[str] = frozenset({"GetValues", "GetHistory", "GetAlarmEvents"})
# Documented only so the test can prove each is refused: these must NEVER be sent.
FORBIDDEN_OPERATIONS = frozenset({
    "SetValues", "ForceValues", "UnforceValues", "AcknowledgeAlarmEvents", "Subscribe", "GetNotification",
    "Renew", "Unsubscribe", "GetUpdatedAlarmEvents"})


class EwsError(RuntimeError):
    """Base class. Messages are fixed texts: no credentials, no ids, no vendor text."""


class AuthenticationFailed(EwsError):
    """HTTP 401/403. Never retried: repeated bad logins lock EBO accounts."""
    category = ErrorCategory.AUTHENTICATION   # SDK taxonomy label only; 401 and 403 are not told apart here


class OperationNotAllowed(EwsError):
    """A SOAP operation outside the read-only allowlist was requested."""
    category = ErrorCategory.UNSUPPORTED_CAPABILITY


class EwsTimeout(EwsError):
    """``phase`` is 'connect' or 'read' when the transport trace identifies it (see ``ZeepEwsClient.take_trace``), else None (unknown)."""
    category = ErrorCategory.TIMEOUT

    def __init__(self, message: str = "request timed out", phase: str | None = None):
        super().__init__(message)
        self.phase = phase


class EwsTransportError(EwsError):
    category = ErrorCategory.CONNECTION


class EwsSchemaMismatch(EwsError):
    """The server's WSDL or response does not have the shape this client assumes."""
    category = ErrorCategory.PROTOCOL


class HttpStatusError(Exception):
    """Raised by an invoker for a non-success HTTP status (kept zeep-free so it is testable)."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


@dataclass(frozen=True)
class EwsItem:
    """One item as listed or read. Value/State/Writeable/Forceable are deliberately dropped (no readings in phase 1)."""
    id: str
    name: str | None = None
    type: str | None = None
    description: str | None = None
    unit: str | None = None
    enum_id: str | None = None


@dataclass(frozen=True)
class IdError:
    """A per-id failure delivered inside a successful response (INVALID_ID, INVALID_REFERENCE, TIMEOUT)."""
    id: str
    code: str
    pattern: str = ""   # redacted word shape of the vendor message (diagnostics only; see _fingerprint)


@dataclass(frozen=True)
class EwsResult:
    items: tuple[EwsItem, ...] = ()
    errors: tuple[IdError, ...] = ()
    more_data_ref: str | None = None


@runtime_checkable
class EwsClient(Protocol):
    """The allowlisted operations. Implementations must refuse everything else."""

    def get_web_service_information(self) -> Mapping[str, Any]: ...
    def get_container_items(self, ids: Sequence[str], more_data_ref: str | None = None) -> EwsResult: ...
    def get_items(self, ids: Sequence[str], more_data_ref: str | None = None) -> EwsResult: ...
    def get_enums(self, ids: Sequence[str], more_data_ref: str | None = None) -> Mapping[str, Any]: ...


# --------------------------------------------------------------------------- response parsing (plain dicts)
# Shapes below follow the live server's WSDL (``python -m connectors.ebo_ews wsdl-shape``), applied to zeep objects
# serialised with zeep.helpers.serialize_object. Keys are matched case-insensitively and by operation-prefixed suffix.
def _lower(node: Mapping[str, Any]) -> dict[str, Any]:
    return {str(k).lower(): v for k, v in node.items()}


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _walk(node: Any, skip: frozenset[str]):
    """Yield every mapping in the tree that carries an ``id`` key, without descending into ``skip`` keys."""
    if isinstance(node, Mapping):
        low = _lower(node)
        if "id" in low and isinstance(low["id"], (str, int)):
            yield low
        for key, child in low.items():
            if key not in skip and isinstance(child, (Mapping, list, tuple)):
                yield from _walk(child, skip)
    elif isinstance(node, (list, tuple)):
        for child in node:
            yield from _walk(child, skip)


_ERROR_CODES = (("invalid_reference", "INVALID_REFERENCE"), ("invalid reference", "INVALID_REFERENCE"),
                ("invalid_id", "INVALID_ID"), ("invalid id", "INVALID_ID"),
                ("timeout", "TIMEOUT"), ("time out", "TIMEOUT"), ("timed out", "TIMEOUT"))


def _error_code(*texts: Any) -> str:
    """ErrorResult carries {Id, Message}. Only a known code is kept; the message itself is never stored or shown."""
    for text in texts:
        low = str(text or "").lower()
        for needle, code in _ERROR_CODES:
            if needle in low:
                return code
    return "UNKNOWN"


def _fingerprint(message: Any) -> str:
    """Word shape of a vendor message for diagnostics: lower-case alphabetic words only, everything else (ids, paths,
    numbers, quoted names) becomes <x>, at most 12 words. The discoverer additionally redacts any word that is a known
    site name or id segment. The raw message is never stored."""
    out: list[str] = []
    for token in str(message or "").split()[:30]:
        token = token.strip(".,:;()[]'\"")
        word = token.lower() if re.fullmatch(r"[A-Za-z_]{1,20}", token) else "<x>"
        if word != "<x>" or not out or out[-1] != "<x>":
            out.append(word)
    return " ".join(out[:12])


def _ending(low: Mapping[str, Any], suffix: str) -> Any:
    """Response members are prefixed with the operation name (GetContainerItemsStatus, ...Items, ...ErrorResults)."""
    return next((v for k, v in low.items() if k.endswith(suffix)), None)


def parse_result(response: Any) -> EwsResult:
    """Shapes from the live WSDL (wsdl-shape): <Op>Status{MoreDataAvailable, MoreDataRef}, <Op>ErrorResults/ErrorResult
    {Id, Message}, <Op>Items. GetContainerItems nests each requested container's children under ContainerItem/Items
    (ContainerItems, ValueItems, HistoryItems, AlarmItems); the requested container itself is not a child."""
    if not isinstance(response, Mapping):
        raise EwsSchemaMismatch("response is not an object")
    low = _lower(response)
    status = _ending(low, "status")
    more = None
    if isinstance(status, Mapping):
        st = _lower(status)
        if st.get("moredataavailable") is not False:
            more = _text(st.get("moredataref"))
    errors = [IdError(str(rec["id"]), _error_code(rec.get("message"), rec.get("error"), rec.get("code")),
                      _fingerprint(rec.get("message") or rec.get("error") or rec.get("code")))
              for rec in _walk(_ending(low, "errorresults"), frozenset())]
    root = _ending(low, "items")
    selves = _lower(root).get("containeritem") if isinstance(root, Mapping) else None
    if selves is not None:
        nodes: list[Any] = [_lower(c).get("items") for c in (selves if isinstance(selves, list) else [selves]) if isinstance(c, Mapping)]
    else:
        nodes = [root]
    items = []
    for rec in (r for node in nodes for r in _walk(node, frozenset())):
        unit = _text(rec.get("unit"))
        items.append(EwsItem(id=str(rec["id"]), name=_text(rec.get("name")), type=(_text(rec.get("type")) or "").lower() or None,
                             description=_text(rec.get("description")),
                             unit=None if unit is None or unit.lower() == "none" else unit,
                             enum_id=_text(rec.get("enumid"))))
    return EwsResult(tuple(items), tuple(errors), more)


def flatten_information(response: Any) -> dict[str, str]:
    """GetWebServiceInformation as {lowercased key: text} over every scalar leaf (key names only matter to discovery)."""
    out: dict[str, str] = {}

    def visit(node: Any) -> None:
        if isinstance(node, Mapping):
            for key, child in node.items():
                if isinstance(child, (Mapping, list, tuple)):
                    visit(child)
                elif _text(child) is not None:
                    out.setdefault(str(key).lower(), str(child).strip())
        elif isinstance(node, (list, tuple)):
            for child in node:
                visit(child)

    visit(response)
    return out


# --------------------------------------------------------------------------- zeep implementation
def _tracing_adapter(trace: list[dict[str, Any]], clock: Callable[[], float]) -> Any:
    """An HTTPAdapter that appends one timing/outcome entry per HTTP exchange (the digest handshake sends two) and changes nothing else.
    ``requests`` is imported here so importing this module stays free of it."""
    import requests
    from requests.adapters import HTTPAdapter

    class TracingAdapter(HTTPAdapter):
        def send(self, request, **kwargs):  # noqa: ANN001
            started, leg = clock(), "Authorization" in request.headers
            outcome = "error"
            try:
                response = super().send(request, **kwargs)
                outcome = f"http_{response.status_code}"
                return response
            except requests.exceptions.ConnectTimeout:
                outcome = "connect_timeout"
                raise
            except requests.exceptions.ReadTimeout:
                outcome = "read_timeout"
                raise
            except requests.exceptions.Timeout:
                outcome = "timeout_unspecified"
                raise
            except requests.exceptions.ConnectionError:
                outcome = "connection_error"
                raise
            except Exception as exc:
                outcome = "error_" + type(exc).__name__
                raise
            finally:
                trace.append({"n": len(trace) + 1, "seconds": round(clock() - started, 3), "outcome": outcome, "digest_leg": leg})

    return TracingAdapter()


Invoker = Callable[[str, Mapping[str, Any]], Any]


class ZeepEwsClient:
    """EwsClient over SOAP/zeep with HTTP Digest (SHA-256). One instance = one auth circuit breaker."""

    def __init__(self, config: EboConfig, *, invoker: Invoker | None = None,
                 clock: Callable[[], float] = time.monotonic, extra_operations: frozenset[str] = frozenset(),
                 wsdl_file: Any = None):
        if not frozenset(extra_operations) <= PHASE2_READ_OPERATIONS:
            raise OperationNotAllowed("only the approved phase-2 read operations can be enabled")
        self._extra = frozenset(extra_operations)
        self._wsdl_file = None if wsdl_file is None else str(wsdl_file)   # a SAVED WSDL: loaded from disk, never fetched
        self._config = config
        self._invoker = invoker  # tests inject a fake; None = real zeep, built lazily on first send
        self._zeep: Any = None
        self._tripped = False
        self._tls_logged = False
        self._lock = threading.RLock()   # ONE HTTP exchange sequence at a time per client: nonce counts then reach the server in order, and EBO is never hit in parallel by one client
        self._clock = clock
        self._trace: list[dict[str, Any]] = []   # HTTP exchanges since the last ``take_trace``: timing and outcome only

    def __repr__(self) -> str:
        return "ZeepEwsClient(...)"

    @property
    def tripped(self) -> bool:
        return self._tripped

    def take_trace(self) -> list[dict[str, Any]]:
        """The HTTP exchanges recorded since the last call (and clears them). Each: ``n``, ``seconds`` (until the response headers, or until the
        failure), ``outcome`` (``http_<status>``, ``connect_timeout``, ``read_timeout``, ``timeout_unspecified``, ``connection_error``,
        ``error_<ClassName>``) and ``digest_leg`` (True when the request carried an Authorization header). No URL, header value, body or id."""
        trace = list(self._trace)
        self._trace.clear()           # in place: the tracing adapter keeps appending to THIS list object
        return trace

    def _timeout(self) -> "EwsTimeout":
        last = self._trace[-1]["outcome"] if self._trace else None
        return EwsTimeout("request timed out", {"connect_timeout": "connect", "read_timeout": "read"}.get(last))

    # -- allowlisted operations -------------------------------------------------
    def get_web_service_information(self) -> Mapping[str, Any]:
        return flatten_information(self._send("GetWebServiceInformation", {}))

    def get_container_items(self, ids: Sequence[str], more_data_ref: str | None = None) -> EwsResult:
        return parse_result(self._send("GetContainerItems", self._ids_payload(ids, more_data_ref)))

    def get_items(self, ids: Sequence[str], more_data_ref: str | None = None) -> EwsResult:
        return parse_result(self._send("GetItems", self._ids_payload(ids, more_data_ref)))

    def get_enums(self, ids: Sequence[str], more_data_ref: str | None = None) -> Mapping[str, Any]:
        response = self._send("GetEnums", self._ids_payload(ids, more_data_ref))
        return response if isinstance(response, Mapping) else {}

    def get_container_items_raw(self, ids: Sequence[str]) -> Mapping[str, Any]:
        """The allowlisted GetContainerItems reply as plain data (first page only), for callers that need fields ``parse_result`` drops."""
        response = self._send("GetContainerItems", self._ids_payload(ids, None))
        return response if isinstance(response, Mapping) else {}

    @staticmethod
    def _ids_payload(ids: Sequence[str], more_data_ref: str | None) -> dict[str, Any]:
        """Transport-neutral request. The real invoker maps it onto the WSDL's own parameter names and types."""
        return {"ids": list(ids), "more_data_ref": more_data_ref}

    def read_raw(self, request: OpsRequest) -> Mapping[str, Any]:
        """One probe read; the response is returned as plain data for the local probe file (nothing is parsed or sent to Core)."""
        if request.operation not in self._extra:
            raise OperationNotAllowed("operation is not enabled for this client")
        response = self._send(request.operation, {"ops_request": request})
        return response if isinstance(response, Mapping) else {}

    # -- the single place SOAP is sent -----------------------------------------
    def _send(self, operation: str, payload: Mapping[str, Any]) -> Any:
        if operation not in ALLOWED_OPERATIONS and operation not in self._extra:  # hard allowlist, checked before anything else
            raise OperationNotAllowed("operation is not on the read-only allowlist")
        with self._lock:
            return self._send_locked(operation, payload)

    def _send_locked(self, operation: str, payload: Mapping[str, Any]) -> Any:
        if self._tripped:
            raise AuthenticationFailed("authentication previously failed; reconfigure before retrying")
        try:
            with self._tls_quiet():
                return (self._invoker or self._invoke_zeep)(operation, payload)
        except HttpStatusError as exc:
            if exc.status in (401, 403):
                self._tripped = True  # never retry: repeated bad logins lock EBO accounts
                raise AuthenticationFailed(f"authentication failed (HTTP {exc.status})") from None
            raise EwsTransportError(f"server returned HTTP {exc.status}") from None
        except EwsError:
            raise
        except DigestError as exc:  # fixed text; raised before any credential is sent, so nothing to trip and no lockout risk
            raise EwsTransportError(f"{exc}") from None
        except TimeoutError:
            raise EwsTimeout("request timed out") from None
        except Exception as exc:  # never let vendor or library text (may echo URLs) escape
            raise EwsTransportError(f"request failed ({type(exc).__name__})") from None

    def _tls_quiet(self):
        """EBO_VERIFY_TLS=false is an explicit operator choice: silence urllib3's per-request warning for THIS client's calls only, and say so once."""
        if self._config.verify_tls:
            return nullcontext()
        if not self._tls_logged:
            self._tls_logged = True
            log.warning("EBO TLS verification is off for this instance (EBO_VERIFY_TLS=false); the server identity is not checked")
        return _ignore_unverified_https()

    def _zeep_service(self) -> Any:
        """Load the WSDL once (a GET, not a SOAP operation) and bind the service to the configured endpoint."""
        import requests  # lazy: only the real transport needs these
        from zeep import Client, Settings
        from zeep.exceptions import TransportError
        from zeep.transports import Transport

        if self._zeep is None:
            cfg = self._config
            session = requests.Session()
            session.auth = Sha256DigestAuth(cfg.user, cfg.password, origin=cfg.base_url)  # strict RFC 7616 SHA-256 / qop=auth (digest.py); no MD5 or other-scheme fallback
            if cfg.ca_file is not None and not os.path.isfile(cfg.ca_file):
                raise EwsTransportError("the configured EBO CA file is missing or unreadable")   # fixed text: no path
            session.verify = cfg.ca_file if cfg.ca_file is not None else cfg.verify_tls   # a CA file REPLACES the default trust store; verification and hostname checks stay on
            session.trust_env = False  # no environment proxies: credentials go to the configured host only
            session.max_redirects = 0
            session.hooks["response"].append(refuse_unauthorized)  # registered before refuse_redirect; neither can see a response the Digest hook answered
            session.hooks["response"].append(refuse_redirect)  # runs before requests would follow a redirect, so the digest login never leaves the host
            adapter = _tracing_adapter(self._trace, self._clock)   # timing/outcome of every HTTP exchange, never content
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            if self._wsdl_file is None:
                class SameHostTransport(Transport):
                    """The session holds the EBO login: the WSDL and every import it names must be on the configured EBO host."""
                    def load(self, url):
                        if not same_origin(url, cfg.base_url):
                            raise TransportError("the WSDL or an import points outside the configured EBO host; refused")
                        return super().load(url)
                transport = SameHostTransport(session=session, timeout=cfg.timeout, operation_timeout=cfg.timeout)
                wsdl_source = cfg.wsdl_url
            else:
                class SavedWsdlTransport(Transport):
                    """SOAP calls use the session; loading the WSDL or any import over http(s) is refused, so no WSDL GET ever happens."""
                    def load(self, url):
                        if str(url).lower().startswith(("http://", "https://")):
                            raise TransportError("the WSDL is read from a saved file; network loading is disabled")
                        return super().load(url)
                transport = SavedWsdlTransport(session=session, timeout=cfg.timeout, operation_timeout=cfg.timeout)
                wsdl_source = self._wsdl_file
            try:
                client = Client(wsdl_source, transport=transport, settings=Settings(strict=False, xml_huge_tree=False))
                binding = next(iter(client.wsdl.bindings))
                service = client.create_service(binding, cfg.endpoint)  # override the placeholder soap:address
            except (TransportError, requests.exceptions.HTTPError) as exc:  # the WSDL fetch raises either one
                raise HttpStatusError(_status_of(exc)) from None
            self._zeep = (client, service)
        return self._zeep

    def _invoke_zeep(self, operation: str, request: Mapping[str, Any]) -> Any:
        import requests
        from zeep.exceptions import Fault, TransportError
        from zeep.helpers import serialize_object

        if operation in PHASE2_READ_OPERATIONS and operation not in VERIFIED_PHASE2_SHAPES:
            # Checked BEFORE the WSDL is loaded: no network call happens for an operation whose shape nobody has verified.
            raise EwsSchemaMismatch(f"{operation}: the request shape is not verified against a WSDL; supply the WSDL and review it first")
        client, service = self._zeep_service()
        try:
            if operation in PHASE2_READ_OPERATIONS:
                from .ops_request import RequestInvalid
                from .wire import request_kwargs   # lazy: wire imports this module for error codes
                try:
                    kwargs = request_kwargs(request["ops_request"])
                except (RequestInvalid, KeyError):
                    raise EwsSchemaMismatch(f"{operation}: the request does not fit the verified shape") from None
            else:
                kwargs = build_kwargs(operation, zeep_params(service, operation), request.get("ids") or [],
                                      request.get("more_data_ref"))
            result = getattr(service, operation)(**kwargs)
        except (TransportError, requests.exceptions.HTTPError) as exc:
            raise HttpStatusError(_status_of(exc)) from None
        except Fault:
            raise EwsTransportError("server returned a SOAP fault") from None
        except (requests.exceptions.Timeout, TimeoutError):
            raise self._timeout() from None
        return serialize_object(result, target_cls=dict)

    def describe_wsdl(self) -> list[str]:
        """Structure (names, types, occurrence) of the allowlisted operations' input and output. No data, no SOAP call."""
        with self._lock:
            _client, service = self._zeep_service()
        return describe_operations(service._binding._operations)


# --------------------------------------------------------------------------- WSDL-driven request building
@dataclass(frozen=True)
class Param:
    """One top-level request parameter as the WSDL declares it. ``fields`` = (name, Param) children of a complex type."""
    name: str
    type_name: str
    repeated: bool = False
    fields: tuple["Param", ...] = ()


def _node(element: Any, name: str, depth: int, seen: frozenset[str]) -> Param:
    xtype = element.type
    type_name = getattr(getattr(xtype, "qname", None), "localname", None) or getattr(xtype, "name", None) or type(xtype).__name__
    children: tuple[Param, ...] = ()
    if hasattr(xtype, "elements") and depth > 0 and type_name not in seen:
        children = tuple(_node(el, n, depth - 1, seen | {type_name}) for n, el in xtype.elements)
    max_occurs = getattr(element, "max_occurs", 1)
    return Param(name, str(type_name), max_occurs == "unbounded" or (isinstance(max_occurs, int) and max_occurs > 1), children)


def zeep_params(service: Any, operation: str) -> dict[str, Param]:
    op = service._binding._operations[operation]
    body = op.input.body.type if op.input.body is not None else None
    found = {n: _node(el, n, 4, frozenset()) for n, el in (body.elements if body is not None else [])}
    for name, attr in (getattr(body, "attributes", None) or []):  # version / metadata are XML attributes in the signature
        found[name] = Param(name, str(getattr(getattr(attr.type, "qname", None), "localname", type(attr.type).__name__)))
    return found


def describe_type(xtype: Any, indent: int, depth: int = 5) -> list[str]:
    pad = "  " * indent
    out: list[str] = []
    for attr_name, attr in getattr(xtype, "attributes", []) or []:
        out.append(f"{pad}@{attr_name}: {getattr(getattr(attr.type, 'qname', None), 'localname', type(attr.type).__name__)}")
    for name, el in getattr(xtype, "elements", []) or []:
        node = _node(el, name, depth, frozenset())
        out.extend(_render(node, indent))
    return out or [f"{pad}(empty)"]


def _render(node: Param, indent: int) -> list[str]:
    out = [f"{'  ' * indent}{node.name}: {node.type_name}{' [repeated]' if node.repeated else ''}"]
    for child in node.fields:
        out.extend(_render(child, indent + 1))
    return out


def build_kwargs(operation: str, params: Mapping[str, Param], ids: Sequence[str], more_data_ref: str | None) -> dict[str, Any]:
    """Map a transport-neutral request onto the WSDL's own parameter names. Never invents a structure: when the
    declared type is not one this function can fill from the schema alone, it raises with the structure to inspect."""
    kwargs: dict[str, Any] = {}
    if "version" in params:
        kwargs["version"] = EWS_VERSION
    id_param = next((p for n, p in params.items() if n.lower().endswith("ids")), None)
    ref_param = next((p for n, p in params.items() if n.lower().endswith("parameter")), None)
    if operation != "GetWebServiceInformation":
        if id_param is None:
            raise EwsSchemaMismatch(f"{operation}: the WSDL declares no ids parameter; run 'wsdl-shape'")
        repeated = [c for c in id_param.fields if c.repeated]
        if len(id_param.fields) != 1 or len(repeated) != 1:
            raise EwsSchemaMismatch(f"{operation}: cannot fill {id_param.type_name} from its declared fields; run 'wsdl-shape'")
        kwargs[id_param.name] = {repeated[0].name: list(ids)}
    if more_data_ref:
        refs = [c for c in (ref_param.fields if ref_param else ()) if "moredataref" in c.name.lower()]
        if len(refs) != 1:
            raise EwsSchemaMismatch(f"{operation}: the WSDL declares no MoreDataRef parameter; run 'wsdl-shape'")
        kwargs[ref_param.name] = {refs[0].name: more_data_ref}
    return kwargs


def _status_of(exc: Any) -> int:
    """HTTP status carried by a zeep TransportError (.status_code) or a requests HTTPError (.response)."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return status if isinstance(status, int) else 0


def describe_operations(operations: Mapping[str, Any]) -> list[str]:
    """Structure of the allowlisted and the phase-2 read operations (the operations the connector may ever call)."""
    lines: list[str] = []
    for op in sorted(ALLOWED_OPERATIONS | PHASE2_READ_OPERATIONS):
        operation = operations.get(op)
        if operation is None:
            lines.append(f"{op}: NOT IN WSDL")
            continue
        lines.append(f"{op}")
        for label, message in (("input", operation.input), ("output", operation.output)):
            lines.append(f"  {label}:")
            lines.extend(describe_type(message.body.type, 2) if message.body is not None else ["    (no body)"])
    return lines


def describe_wsdl_file(path: Any) -> list[str]:
    """Structure from a SAVED WSDL file. Offline by construction: the transport refuses every network access, so a WSDL that
    imports remote schemas fails instead of fetching them. No EBO contact, no credentials."""
    from zeep import Client, Settings
    from zeep.exceptions import TransportError
    from zeep.transports import Transport

    class OfflineTransport(Transport):
        def load(self, url):
            if str(url).lower().startswith(("http://", "https://")):
                raise TransportError("network access is disabled for offline WSDL inspection")
            return super().load(url)

        def get(self, *_a, **_k):
            raise TransportError("network access is disabled for offline WSDL inspection")

        post = post_xml = get

    client = Client(str(path), transport=OfflineTransport(), settings=Settings(strict=False, xml_huge_tree=False))
    binding = next(iter(client.wsdl.bindings.values()))
    return describe_operations(binding._operations)
