"""PostgreSQL connector: the asset list a client exposes in two views, ``anzma_nodes`` and ``anzma_points`` (README.md). Read-only.

Design: docs/plans/specs/mqtt-db-discovery/design.md sections 5 and 6.
  * Three fixed statements (BEGIN ... READ ONLY and one SELECT per view); no SQL is ever built from a setting. No value or timestamp is read.
  * Labels are copied from the columns, never guessed: an empty ``role`` is ``other``, an unknown ``category`` is empty.
  * A bad row is skipped and the listing says incomplete; a missing view or column is an error, never an empty tree.
  * The host is resolved, checked and connected to by that address (libpq ``hostaddr``), so it is not resolved a second time.
  * Driver text can hold the host and the user: it is mapped to a fixed category and dropped.

Ids are the client's own ``external_id`` values.
"""
from __future__ import annotations

import ipaddress
import socket
import ssl
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from connectors.runner.service import peer_blocked
from connectors.sdk import (ConnectionTest, ConnectorFailure, ConnectorHealth, ConnectorManifest, ErrorCategory, ExternalPoint, Page,
                            load_manifest)
from connectors.sdk.inventory_v13 import CATEGORIES, MAX_LABEL_LENGTH, ROLES, LabelledNode

MANIFEST = load_manifest(Path(__file__).with_name("manifest.json"))
MAX_NODES, MAX_POINTS = 50_000, 200_000       # the runtime's and Core's caps
STATEMENT_TIMEOUT_MS = 30_000
MAX_ADDRESSES = 8
DEBIAN_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"   # the runtime image's; libpq's own "system" needs libpq 16
BEGIN_SQL = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"   # one snapshot for both views
# Text is cut by the database at one over MAX_LABEL_LENGTH, so a huge cell never arrives and its row is still skipped as too long.
NODES_SQL = ("SELECT left(external_id::text,129), left(parent_id::text,129), left(role::text,129), left(name::text,129), "
             "left(system::text,129), left(category::text,129), safety, left(number::text,129), left(vendor::text,129) "
             "FROM anzma_nodes LIMIT 50001")
POINTS_SQL = ("SELECT left(external_id::text,129), left(node_id::text,129), left(name::text,129), "
              "left(data_type::text,129), left(unit::text,129) FROM anzma_points LIMIT 200001")
_CHECK_SQL = (NODES_SQL.replace("LIMIT 50001", "LIMIT 0"), POINTS_SQL.replace("LIMIT 200001", "LIMIT 0"))
_BY_STATE = {
    "28000": (ErrorCategory.AUTHENTICATION, "the database refused the account"),
    "28P01": (ErrorCategory.AUTHENTICATION, "the database refused the account"),
    "42501": (ErrorCategory.AUTHORIZATION, "the account may not read the anzma views"),
    "42P01": (ErrorCategory.PROTOCOL, "a required view (anzma_nodes, anzma_points) is missing"),
    "42703": (ErrorCategory.PROTOCOL, "a required view column is missing"),
    "57014": (ErrorCategory.TIMEOUT, "the database query reached its time limit"),
}
_BOOL = {"true": True, "false": False}


def _flag(raw: Any, default: bool) -> bool:
    value = default if raw is None else (_BOOL[raw.lower()] if isinstance(raw, str) else raw)
    if not isinstance(value, bool):
        raise ValueError
    return value


@dataclass(frozen=True)
class PostgresConfig:
    """Separate settings only. A connection string (DSN) is never accepted."""
    host: str = field(repr=False)
    database: str = field(repr=False)
    user: str = field(repr=False)
    port: int = 5432
    tls: bool = True
    ca_file: str | None = None
    timeout: int = 10

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> "PostgresConfig":
        try:
            host, database, user = (str(settings[k]) for k in ("host", "database", "user"))
            port, timeout = int(settings.get("port", 5432)), int(settings.get("timeout_seconds", 10))
            tls, cleartext = _flag(settings.get("tls"), True), _flag(settings.get("allow_cleartext"), False)
            # "/" and "@" select a local socket and "," a list of hosts in the driver; "=" and "://" make a connection string
            if (not 1 <= len(host) <= 253 or any(c in "/\\,@" or c.isspace() or not c.isprintable() for c in host)
                    or any(not 1 <= len(v) <= 63 or not v.isprintable() for v in (database, user))
                    or "=" in database or "://" in database or not 1 <= port <= 65535 or not 1 <= timeout <= 60
                    or not (tls or cleartext)):
                raise ValueError
            ca = settings.get("ca_file")
            return cls(host, database, user, port, tls, str(ca) if ca else None, timeout)
        except (KeyError, TypeError, ValueError):
            raise ValueError("invalid PostgreSQL settings (host, port, database, user, tls/allow_cleartext, ca_file, "
                             "timeout_seconds)") from None


def _psycopg_connect(**params: Any) -> Any:
    import psycopg                       # only needed where an instance really connects
    return psycopg.connect(**params)


def _addresses(config: PostgresConfig) -> list[str]:
    """Every resolved address is checked before any is used; one forbidden address refuses the name."""
    try:
        infos = socket.getaddrinfo(config.host, config.port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        infos = []
    found = list(dict.fromkeys(info[4][0] for info in infos))
    if not found:
        raise ConnectorFailure(ErrorCategory.CONNECTION, "the database host name did not resolve")
    for address in found:
        if peer_blocked(address, strict=False) or (not config.tls and ipaddress.ip_address(address.split("%")[0]).is_global):
            raise ConnectorFailure(ErrorCategory.CONNECTION, "the database address is in a forbidden range", retryable=False)
    return found[:MAX_ADDRESSES]


def _failure(exc: Exception) -> ConnectorFailure:
    """A fixed category and sentence. The driver's text is read only to tell the cases apart and is never kept."""
    known = _BY_STATE.get(getattr(exc, "sqlstate", None))
    if known is None:
        text = str(exc).lower()          # a failed connection carries no SQLSTATE
        if "authentication failed" in text or "no password supplied" in text:
            known = _BY_STATE["28P01"]
        elif "timeout" in text:
            known = (ErrorCategory.TIMEOUT, "the database did not answer in time")
        else:
            known = (ErrorCategory.CONNECTION, "the database could not be read")
    return ConnectorFailure(*known)


def _text(value: Any) -> str | None:
    """A column as label text: None when empty. ``ValueError`` when it is not printable text the contract can carry."""
    if isinstance(value, uuid.UUID) or (isinstance(value, int) and not isinstance(value, bool)):
        value = str(value)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or not value.isprintable() or len(value) > MAX_LABEL_LENGTH:
        raise ValueError
    return value


def _required(value: Any) -> str:
    text = _text(value)
    if text is None:
        raise ValueError
    return text


def _node(row: tuple) -> dict[str, Any]:
    external_id, parent_id, role, name, system, category, safety, number, vendor = row
    if safety is not None and not isinstance(safety, bool):
        raise ValueError
    role, category = _text(role), _text(category)
    return dict(external_id=_required(external_id), asset_type=role or "other", name=_text(name),
                parent_external_id=_text(parent_id), role=role if role in ROLES else "other", system=_text(system),
                category=category if category in CATEGORIES else None, safety=safety, number=_text(number), vendor=_text(vendor))


def _point(row: tuple) -> ExternalPoint:
    external_id, node_id, name, data_type, unit = row
    return ExternalPoint(_required(external_id), _required(node_id), _text(data_type) or "unknown", _text(name), _text(unit))


def _rows(rows: list, parse: Callable[[tuple], Any], key: Callable[[Any], str]) -> tuple[dict[str, Any], int]:
    """``({id: item}, skipped rows)``. Every row of a repeated id is skipped: choosing one would be a guess."""
    parsed, skipped = [], 0
    for row in rows:
        try:
            parsed.append(parse(row))
        except (TypeError, ValueError):
            skipped += 1
    counts = Counter(key(item) for item in parsed)
    kept = {key(item): item for item in parsed if counts[key(item)] == 1}
    return kept, skipped + len(parsed) - len(kept)


def _break_links(nodes: dict[str, dict]) -> int:
    """Remove a parent link that points nowhere or is part of a cycle (the node then goes to Needs placing). Returns how many."""
    broken = 0
    for node in nodes.values():
        if node["parent_external_id"] is not None and node["parent_external_id"] not in nodes:
            node["parent_external_id"], broken = None, broken + 1
    done: set[str] = set()
    for start in nodes:
        path: dict[str, int] = {}
        current = start
        while current is not None and current not in done and current not in path:
            path[current] = len(path)
            current = nodes[current]["parent_external_id"]
        if current in path:
            for member in list(path)[path[current]:]:
                nodes[member]["parent_external_id"], broken = None, broken + 1
        done.update(path)
    return broken


@dataclass(frozen=True)
class _Listing:
    nodes: tuple[LabelledNode, ...]
    points: Mapping[str, tuple[ExternalPoint, ...]]
    complete: bool


def _listing(node_rows: list, point_rows: list) -> _Listing:
    if len(node_rows) > MAX_NODES or len(point_rows) > MAX_POINTS:
        raise ConnectorFailure(ErrorCategory.INVALID_SOURCE_DATA, "the views list more rows than the allowed size", retryable=False)
    nodes, skipped_nodes = _rows(node_rows, _node, lambda n: n["external_id"])
    points, skipped_points = _rows(point_rows, _point, lambda p: p.external_id)
    broken = _break_links(nodes)
    by_node: dict[str, list] = {}
    for point in points.values():
        if point.asset_external_id in nodes:
            by_node.setdefault(point.asset_external_id, []).append(point)
        else:
            skipped_points += 1
    return _Listing(tuple(LabelledNode(**n, holds_points=eid in by_node) for eid, n in nodes.items()),
                    {eid: tuple(found) for eid, found in by_node.items()}, not (skipped_nodes or skipped_points or broken))


def _page(items: tuple, cursor: str | None, limit: int, complete: bool) -> Page:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000 or not (cursor is None or cursor.isdecimal()):
        raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "limit must be 1 to 1000 and the cursor one this adapter returned")
    start = int(cursor or 0)
    return Page(items[start:start + limit], str(start + limit) if start + limit < len(items) else None, complete)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class PostgresConnector:
    manifest: ConnectorManifest = MANIFEST

    def __init__(self, config: PostgresConfig, password: str, connect_factory: Callable[..., Any] | None = None):
        self._config, self._password = config, password
        self._connect = connect_factory or _psycopg_connect
        # shortcut: both views are held in memory until the next walk or close(); stream them if a site outgrows the caps.
        self._cache: _Listing | None = None
        self._last_ok: str | None = None

    def __repr__(self) -> str:
        return "PostgresConnector(...)"

    def close(self) -> None:
        """Sessions are opened and closed per call; only the last listing is dropped."""
        self._cache = None

    # -- database -----------------------------------------------------------------------------------------------------------------
    def _open(self) -> Any:
        c, last = self._config, None
        ca = c.ca_file or ssl.get_default_verify_paths().cafile or DEBIAN_CA_BUNDLE
        tls = {"sslmode": "verify-full", "sslrootcert": ca} if c.tls else {"sslmode": "disable"}
        for address in _addresses(c):
            try:
                return self._connect(
                    host=c.host, hostaddr=address, port=c.port, dbname=c.database, user=c.user, password=self._password,
                    autocommit=True, connect_timeout=c.timeout, gssencmode="disable", client_encoding="utf8",
                    application_name="anzma-connector", keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3,
                    options=f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}", **tls)
            except Exception as exc:     # noqa: BLE001 - mapped; the text is dropped
                last = _failure(exc)
                if last.category is ErrorCategory.AUTHENTICATION:
                    break
        raise last

    def _read(self, statements: tuple[str, ...]) -> list[list]:
        """Run the fixed statements in one read-only transaction; closing the session ends it."""
        connection = self._open()
        failure = None
        try:
            connection.execute(BEGIN_SQL)
            results = [connection.execute(sql).fetchall() for sql in statements]
        except Exception as exc:         # noqa: BLE001 - mapped; raised outside the block so the driver's error is not chained
            failure = _failure(exc)
        finally:
            connection.close()
        if failure:
            raise failure
        self._last_ok = _now()
        return results

    def _listed(self) -> _Listing:
        if self._cache is None:
            self._cache = _listing(*self._read((NODES_SQL, POINTS_SQL)))
        return self._cache

    # -- lifecycle ----------------------------------------------------------------------------------------------------------------
    def test_connection(self) -> ConnectionTest:
        """Proves the account, both views and their columns; reads no row."""
        started, checked_at = time.monotonic(), _now()
        try:
            self._read(_CHECK_SQL)
        except ConnectorFailure as exc:
            ms = int((time.monotonic() - started) * 1000)
            return ConnectionTest(False, checked_at, self.manifest.capabilities, ms, exc.category.value, exc.message)
        return ConnectionTest(True, checked_at, self.manifest.capabilities, int((time.monotonic() - started) * 1000))

    def health(self) -> ConnectorHealth:
        result = self.test_connection()
        if result.ok:
            return ConnectorHealth("CONNECTED", result.checked_at, result.checked_at, None, None, None, result.latency_ms)
        return ConnectorHealth("DISCONNECTED", result.checked_at, self._last_ok, result.checked_at, result.error_code, result.message,
                               result.latency_ms)

    # -- discovery ----------------------------------------------------------------------------------------------------------------
    def discover_nodes(self, *, cursor: str | None = None, limit: int = 100) -> Page[LabelledNode]:
        """The first page reads both views again; later pages come from that read."""
        if cursor is None:
            self._cache = None
        listing = self._listed()
        return _page(listing.nodes, cursor, limit, listing.complete)

    def discover_points(self, asset_external_id: str, *, cursor: str | None = None, limit: int = 100) -> Page[ExternalPoint]:
        listing = self._listed()
        return _page(listing.points.get(asset_external_id, ()), cursor, limit, listing.complete)
