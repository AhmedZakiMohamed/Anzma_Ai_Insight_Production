"""Read-only breadth-first discovery of assets and points over an EwsClient.

Ids are opaque strings; only parent derivation parses path segments (see DESIGN.md). Logs and reports carry counts
and shapes, never ids or names.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import threading
import uuid
from urllib.parse import unquote
import time
import zlib
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from connectors.sdk import ExternalAsset, ExternalNode, ExternalPoint

from .client import (AuthenticationFailed, EwsClient, EwsError, EwsItem, EwsResult, EwsTimeout, IdError)
from .config import EboConfig
from .diagnostics import DiagnosticRecorder, ErrorRecord, request_entry

log = logging.getLogger("anzma.connectors.ebo_ews")

CONTAINER_PREFIX = "00"
VALUE_PREFIXES = {"01", "11"}
ALARM_PREFIX, HISTORY_PREFIX = "02", "03"
GRAPHIC_TYPE = "graphic"
PROGRAM_TYPE = "mentaprogram"
ROOT_TYPE = "server"  # the root's own type is not listed anywhere; see DESIGN.md
DATA_TYPES = {"boolean": "boolean", "double": "float", "integer": "integer", "long": "integer",
              "string": "string", "datetime": "datetime"}
ITEM_BATCH = 20                 # ids per GetItems request
MAX_PAGES_PER_REQUEST = 50      # MoreDataRef follow-ups for one set of ids
ROOT_ATTEMPTS = 3
MAX_CURSOR_CHARS = 16384
MAX_CURSOR_BYTES_DECOMPRESSED = 1 << 20
MAX_FRONTIER = 20000
NODE_CALL_SECONDS = 10.0        # discover_nodes starts no further batch after this long, so the caller can stop or time out the walk

# incomplete reasons (counts only)
NODE_CAP, DEPTH_CAP = "node_cap", "depth_cap"
CONTAINER_TIMEOUT, CONTAINER_INVALID, CONTAINER_ERROR = "container_timeout", "container_invalid", "container_error"
PAGING_CUT, POINT_DETAIL_MISSING = "paging_cut", "point_detail_missing"
ITEM_ERROR, UNRELATED_ERROR = "item_error", "unrelated_error"  # an ErrorResult for an id we did not request
PARENT_UNLISTED = "parent_unlisted"   # raw tree: a node of a resumed walk whose listing parent was not seen in this process (counted)


class DiscoveryError(EwsError):
    """Discovery cannot continue. Fixed message, no ids."""


class InvalidCursor(DiscoveryError):
    pass


class RootDiscoveryFailed(DiscoveryError):
    pass


def kind_of(item_id: str) -> str:
    return item_id[:2] if len(item_id) >= 3 and item_id[2] == "/" else ""


def parent_of(item_id: str) -> str | None:
    """The only place an id is parsed: the id path minus its last segment, with prefix 00."""
    segments = item_id.split("/")[1:]
    return CONTAINER_PREFIX + "/" + "/".join(segments[:-1]) if len(segments) > 1 else None


def _is_value(item: EwsItem) -> bool:
    return kind_of(item.id) in VALUE_PREFIXES


def _is_container(item: EwsItem) -> bool:
    return kind_of(item.id) == CONTAINER_PREFIX


@dataclass
class DiscoveryReport:
    """Counts only. Never contains an id or a name."""
    requests: Counter = field(default_factory=Counter)        # by operation
    retries: int = 0
    containers_listed: int = 0
    containers_by_type: Counter = field(default_factory=Counter)
    nodes_seen: int = 0
    assets_by_type: Counter = field(default_factory=Counter)
    points_by_data_type: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)         # graphic, alarm, history, other
    error_codes: Counter = field(default_factory=Counter)     # per-id ErrorResults by classified code
    error_relations: Counter = field(default_factory=Counter) # ids we did NOT request: "<prefix>:<relation to the request>"
    error_patterns: Counter = field(default_factory=Counter)  # redacted word shapes of the vendor messages
    incomplete_reasons: Counter = field(default_factory=Counter)
    request_seconds: float = 0.0
    max_request_seconds: float = 0.0
    resume_cursor: str | None = None                          # set when a cap stopped the walk and the frontier fits

    @property
    def complete(self) -> bool:
        return not self.incomplete_reasons

    def reasons_text(self) -> str:
        return ", ".join(f"{k}={v}" for k, v in sorted(self.incomplete_reasons.items())) or "none"

    def as_dict(self) -> dict[str, Any]:
        return {"complete": self.complete, "requests": dict(self.requests), "retries": self.retries,
                "containers_listed": self.containers_listed, "containers_by_type": dict(self.containers_by_type),
                "nodes_seen": self.nodes_seen, "assets_by_type": dict(self.assets_by_type),
                "points_by_data_type": dict(self.points_by_data_type), "skipped": dict(self.skipped),
                "error_codes": dict(self.error_codes), "error_relations": dict(self.error_relations), "error_patterns": dict(self.error_patterns),
                "incomplete_reasons": dict(self.incomplete_reasons),
                "request_seconds": round(self.request_seconds, 3),
                "max_request_seconds": round(self.max_request_seconds, 3),
                "has_resume_cursor": self.resume_cursor is not None}


@dataclass(frozen=True)
class Frontier:
    id: str
    name: str | None
    type: str | None
    depth: int
    asset_ancestor: str | None   # nearest ancestor that is an asset
    location: str                # ancestor names joined with " / "


# --------------------------------------------------------------------------- cursor
def encode_cursor(queue, nodes: int, reasons: Mapping[str, int]) -> str | None:
    """Opaque, size-bounded encoding of the breadth-first frontier. None when it does not fit the bound."""
    body = {"v": 1, "n": nodes, "rc": dict(reasons),
            "q": [[f.id, f.name, f.type, f.depth, f.asset_ancestor, f.location] for f in queue]}
    text = base64.urlsafe_b64encode(zlib.compress(json.dumps(body, separators=(",", ":")).encode("utf-8"), 9)).decode("ascii")
    return text if len(text) <= MAX_CURSOR_CHARS else None


def decode_cursor(cursor: str) -> tuple[list[Frontier], int, Counter]:
    bad = InvalidCursor("cursor is malformed")
    if not isinstance(cursor, str) or not cursor or len(cursor) > MAX_CURSOR_CHARS or not cursor.isascii():
        raise bad
    try:
        inflater = zlib.decompressobj()
        raw = inflater.decompress(base64.urlsafe_b64decode(cursor.encode("ascii")), MAX_CURSOR_BYTES_DECOMPRESSED)
        if inflater.unconsumed_tail:
            raise bad
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict) or body.get("v") != 1 or not isinstance(body.get("q"), list) \
                or len(body["q"]) > MAX_FRONTIER or not isinstance(body.get("n"), int) or body["n"] < 0 \
                or not isinstance(body.get("rc"), dict):
            raise bad
        queue = []
        for row in body["q"]:
            if not (isinstance(row, list) and len(row) == 6 and isinstance(row[0], str) and row[0].startswith("00/")
                    and len(row[0]) <= 1024 and all(r is None or isinstance(r, str) for r in (row[1], row[2], row[4]))
                    and isinstance(row[3], int) and 0 <= row[3] <= 1000 and isinstance(row[5], str)):
                raise bad
            queue.append(Frontier(*row))
        if not all(isinstance(k, str) and isinstance(v, int) and v >= 0 for k, v in body["rc"].items()):
            raise bad
        return queue, body["n"], Counter(body["rc"])
    except InvalidCursor:
        raise
    except (binascii.Error, ValueError, zlib.error, UnicodeDecodeError):
        raise bad from None


# --------------------------------------------------------------------------- the walker
class Discoverer:
    """Holds the per-run report and the cache of value children per asset. One instance per connector.

    A walk starts at ``cursor=None`` and drops everything the previous walk kept. The public methods hold one lock, so two
    threads never change that state at the same time."""

    def __init__(self, client: EwsClient, config: EboConfig, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.client, self.config, self._sleep, self._clock = client, config, sleep, clock
        self.report = DiscoveryReport()
        self._root: str | None = config.root_id
        self._values: dict[str, tuple[EwsItem, ...]] = {}   # asset id -> its directly held value items
        self.raw_nodes: list[ExternalNode] = []             # inventory/1.2: EVERY listed container of the current walk, folders too
        self._raw_parent: dict[str, str] = {}               # container id -> the container whose listing returned it
        self._first_request = True
        self._requested: set[str] = set()   # every container id ever requested (diagnostics only)
        self._children_seen: set[str] = set()  # every id ever returned as a child (diagnostics only)
        self.diagnostics: DiagnosticRecorder | None = None   # opt-in, passive (see diagnostics.py)
        self._ordinal = 0                                    # request counter for diagnostics
        self._origin: dict[int, tuple[Any, int, str]] = {}   # id(IdError) -> (error, request ordinal, operation)
        self._known: set[str] = set()   # lower-case words of names and id segments seen: redacted from error patterns
        self._lock = threading.RLock()
        self._pending: tuple[str, str, int, tuple[Frontier, ...], int] | None = None  # discover_nodes: cursor, walk id, page, queue, nodes

    def _learn(self, items) -> None:
        for item in items:
            for text in (item.name, *item.id.split("/")[1:]):
                self._known.update(w.lower() for w in re.findall(r"[A-Za-z]{3,}", text or ""))

    def _relation(self, err_id: str, asked: list[str], listed: set[str]) -> str:
        """How an ErrorResult id relates to what was requested, as fixed labels only: '<2-digit prefix>:<relation>'.
        Checked in this order; the first match wins."""
        kind = kind_of(err_id) if kind_of(err_id).isdigit() else "x"
        tail = err_id[2:]
        norm = lambda v: re.sub(r"\s+", " ", unquote(v)).strip().casefold()  # noqa: E731
        if err_id in listed:
            rel = "also_listed"
        elif parent_of(err_id) in asked:
            rel = "child_of_requested"
        elif any(tail.startswith(a[2:] + "/") for a in asked):
            rel = "deeper_descendant"
        elif any(norm(err_id[2:]) == norm(a[2:]) for a in asked):
            rel = "variant_of_requested"      # same id up to case / whitespace / %-encoding
        elif any(a[2:].startswith(tail + "/") for a in asked):
            rel = "ancestor_of_requested"
        elif err_id in self._requested:
            rel = "requested_in_other_request"
        elif err_id in self._children_seen:
            rel = "seen_as_child_not_requested"
        elif parent_of(err_id) in {parent_of(a) for a in asked}:
            rel = "sibling_of_requested"
        else:
            rel = "unrelated"
        return f"{kind}:{rel}"

    def _record_error(self, err: IdError, relation: str | None = None) -> None:
        rep = self.report
        rep.error_codes[err.code] += 1   # the real code, whether or not the id was one we asked for
        if relation:
            rep.error_relations[relation] += 1
        words = ["<x>" if w in self._known else w for w in err.pattern.split()]
        shape = " ".join(w for i, w in enumerate(words) if not (w == "<x>" and i and words[i - 1] == "<x>")) or "(empty)"
        key = shape if shape in rep.error_patterns or len(rep.error_patterns) < 20 else "other"
        rep.error_patterns[key] += 1

    def reset_report(self) -> None:
        self.report = DiscoveryReport()
        self._ordinal = 0
        self._origin.clear()
        if self.diagnostics is not None:
            self.diagnostics.clear()  # a new walk starts a new ordinal sequence

    def _note_all(self, errors, operation: str, asked: list[str], items, phase: str) -> None:
        """Diagnostics only, for errors the counting code does not classify (retries, root probe, GetItems)."""
        if self.diagnostics is None:
            return
        listed = {i.id for i in items}
        for e in errors:
            self._note(e, operation, "requested_id" if e.id in asked else self._relation(e.id, asked, listed), asked, phase)

    def _note(self, err: IdError, operation: str, relation: str, asked: list[str], phase: str) -> None:
        if self.diagnostics is None:
            return
        _e, ordinal, op = self._origin.get(id(err), (err, 0, operation))
        self.diagnostics.add(ErrorRecord(ordinal, op, phase, err.id, err.code, relation, len(asked), err.pattern))

    # -- request plumbing --------------------------------------------------------
    def _call(self, operation: str, fn: Callable[..., Any], *args: Any) -> Any:
        if not self._first_request and self.config.request_delay:
            self._sleep(self.config.request_delay)
        self._first_request = False
        self._ordinal += 1
        started = self._clock()
        result, outcome = None, "ok"
        try:
            result = fn(*args)
            return result
        except EwsTimeout:
            outcome = "request_timeout"
            raise
        except EwsError as exc:
            outcome = "client_error_" + type(exc).__name__.lower()
            raise
        finally:
            took = self._clock() - started
            if self.diagnostics is not None:
                self.diagnostics.add_request(request_entry(self._ordinal, operation, args, result, outcome, took))
            self.report.requests[operation] += 1
            self.report.request_seconds += took
            self.report.max_request_seconds = max(self.report.max_request_seconds, took)

    def _paged(self, operation: str, fn: Callable[..., EwsResult], ids: list[str]) -> tuple[list[EwsItem], list[IdError], bool]:
        """All pages for one set of ids. Returns (items, per-id errors, paging_cut). A transport timeout of the whole
        request is reported as TIMEOUT for every id so the caller's single retry applies."""
        items: list[EwsItem] = []
        errors: list[IdError] = []
        ref, seen = None, set()
        for _ in range(MAX_PAGES_PER_REQUEST):
            try:
                result = self._call(operation, fn, ids, ref)
            except EwsTimeout:
                synth = [IdError(i, "TIMEOUT") for i in ids]
                self._remember(synth, operation)
                return items, errors + synth, False
            items.extend(result.items)
            errors.extend(result.errors)
            self._remember(result.errors, operation)
            if not result.more_data_ref:
                return items, errors, False
            if result.more_data_ref in seen:
                return items, errors, True
            seen.add(result.more_data_ref)
            ref = result.more_data_ref
        return items, errors, True

    def _remember(self, errors, operation: str) -> None:
        if self.diagnostics is not None:
            for e in errors:
                self._origin[id(e)] = (e, self._ordinal, operation)

    # -- root ---------------------------------------------------------------------
    def resolve_root(self) -> str:
        if self._root:
            return self._root
        info = self._call("GetWebServiceInformation", self.client.get_web_service_information)
        low = {str(k).lower(): str(v) for k, v in info.items()}
        name = next((low[k] for k in ("servername", "server", "name") if low.get(k)), None)
        found = next((low[k] for k in ("rootid", "id", "serverid") if low.get(k)), None)  # ASSUMED field names
        candidates: list[str] = []
        for cand in ((CONTAINER_PREFIX + "/" + name) if name else None, found,
                     (CONTAINER_PREFIX + found[2:]) if found and found[2:3] == "/" else None):
            if cand and cand not in candidates:
                candidates.append(cand)
        candidates = candidates[:ROOT_ATTEMPTS]
        for cand in candidates:
            if not cand.startswith("00/"):
                continue
            _items, errors, _cut = self._paged("GetContainerItems", self.client.get_container_items, [cand])
            self._note_all(errors, "GetContainerItems", [cand], _items, "root_probe")
            if not any(e.code in {"INVALID_ID", "INVALID_REFERENCE"} for e in errors):
                self._root = cand
                return cand
        raise RootDiscoveryFailed(
            f"could not find a working root container after {len(candidates)} attempt(s); set EBO_ROOT_ID")

    # -- one listing (batch + single retry of per-id timeouts) -----------------------
    def _list(self, ids: list[str]) -> tuple[dict[str, list[EwsItem]], dict[str, str]]:
        """Children grouped by listed container, and failures {id: reason}. Retries a TIMEOUT once, alone."""
        children: dict[str, list[EwsItem]] = {i: [] for i in ids}
        failed: dict[str, str] = {}

        self._requested.update(ids)

        def absorb(items: list[EwsItem], asked: list[str]) -> None:
            self._learn(items)
            self._children_seen.update(i.id for i in items)
            for item in items:
                parent = parent_of(item.id)
                if parent in children and parent in asked:
                    children[parent].append(item)
                else:
                    kind = kind_of(item.id)
                    self.report.skipped["unattributed_" + (kind if kind.isdigit() else "x")] += 1

        items, errors, cut = self._paged("GetContainerItems", self.client.get_container_items, ids)
        absorb(items, ids)
        if cut:
            self.report.incomplete_reasons[PAGING_CUT] += 1
        retry = []
        listed = {i.id for i in items}
        for err in errors:
            if err.id not in children:
                # An error for an id we did not request (observed live: TIMEOUT / INVALID_REFERENCE, never for a
                # requested container). It is NOT treated as success: the result stays incomplete, under its own reason.
                relation = self._relation(err.id, ids, listed)
                self._record_error(err, relation)
                self._note(err, "GetContainerItems", relation, ids, "listing")
                tied = relation.split(":")[1] in {"also_listed", "child_of_requested", "deeper_descendant", "variant_of_requested"}
                self.report.incomplete_reasons[ITEM_ERROR if tied else UNRELATED_ERROR] += 1
                continue
            self._record_error(err)
            self._note(err, "GetContainerItems", "requested_id", ids, "listing")
            if err.code == "TIMEOUT":
                retry.append(err.id)
            else:
                failed[err.id] = CONTAINER_INVALID if err.code.startswith("INVALID") else CONTAINER_ERROR
        for cid in retry:
            self.report.retries += 1
            children[cid] = []
            items, errors, cut = self._paged("GetContainerItems", self.client.get_container_items, [cid])
            self._note_all(errors, "GetContainerItems", [cid], items, "retry")
            absorb(items, [cid])
            if cut:
                self.report.incomplete_reasons[PAGING_CUT] += 1
            if any(e.id == cid for e in errors):  # one retry only: it almost never recovers
                failed[cid] = CONTAINER_TIMEOUT
        return children, failed

    # -- assets -----------------------------------------------------------------------
    def _new_walk(self) -> deque:
        """Forget the previous walk (report, diagnostics, caches, raw tree, pending cursor) and queue the root."""
        self.reset_report()
        self._pending = None
        self._values.clear()
        self._requested.clear()
        self._children_seen.clear()
        self._known.clear()
        self.raw_nodes, self._raw_parent = [], {}
        root = self.resolve_root()
        return deque([Frontier(root, root.split("/")[-1], ROOT_TYPE, 0, None, "")])

    def discover_assets(self, cursor: str | None, limit: int) -> tuple[tuple[ExternalAsset, ...], str | None, bool]:
        with self._lock:
            return self._discover_assets(cursor, limit)

    def _discover_assets(self, cursor: str | None, limit: int) -> tuple[tuple[ExternalAsset, ...], str | None, bool]:
        cfg, rep = self.config, self.report
        if cursor is None:
            queue = self._new_walk()
            rep, nodes, carried = self.report, 0, Counter()
        else:
            frontier, nodes, carried = decode_cursor(cursor)
            queue = deque(frontier)
        rep.incomplete_reasons.update(carried - rep.incomplete_reasons)  # keep the cumulative, monotonic view
        assets: list[ExternalAsset] = []
        rep.resume_cursor = None
        while queue:
            if nodes >= cfg.max_nodes:
                rep.incomplete_reasons[NODE_CAP] = max(rep.incomplete_reasons[NODE_CAP], 1)
                rep.resume_cursor = encode_cursor(queue, nodes, rep.incomplete_reasons)
                queue.clear()
                break
            if len(assets) >= limit:
                token = encode_cursor(queue, nodes, rep.incomplete_reasons)
                if token is not None:  # when the frontier does not fit the bound, keep walking until it does
                    rep.nodes_seen = max(rep.nodes_seen, nodes)
                    return tuple(assets), token, rep.complete
            nodes += self._step(queue, min(cfg.container_batch, max(1, limit - len(assets))), assets)
        rep.nodes_seen = max(rep.nodes_seen, nodes)
        return tuple(assets), None, rep.complete

    def _step(self, queue: deque, take: int, assets: list) -> int:
        """List the next ``take`` containers of ``queue``: append their nodes and assets, queue their subcontainers.
        Returns the number of children seen (what ``max_nodes`` counts)."""
        cfg, rep, nodes = self.config, self.report, 0
        batch = [queue.popleft() for _ in range(min(take, len(queue)))]
        children, failed = self._list([b.id for b in batch])
        for entry in batch:
            reason = failed.get(entry.id)
            if reason:
                rep.incomplete_reasons[reason] += 1
                continue
            rep.containers_listed += 1
            rep.containers_by_type[entry.type or "unknown"] += 1
            kids = children[entry.id]
            nodes += len(kids)
            values = tuple(k for k in kids if _is_value(k))
            is_asset = bool(values)
            # raw tree (1.2): the container is kept whether or not it holds values; no classification, EBO's own type.
            # The walk root (depth 0; may sit below the server) has no parent. A resumed walk in a NEW Discoverer has not seen
            # who listed a node: its parent stays None (never guessed from the id) and the walk is counted incomplete.
            parent = self._raw_parent.get(entry.id)
            if parent is None and entry.depth > 0:
                rep.incomplete_reasons[PARENT_UNLISTED] += 1
            self.raw_nodes.append(ExternalNode(
                external_id=entry.id, asset_type=entry.type or "unknown", name=entry.name,
                parent_external_id=parent, location=entry.location or None,
                metadata={"kind": "program"} if entry.type == PROGRAM_TYPE else None, holds_points=is_asset))
            if is_asset:
                self._values[entry.id] = values
                rep.assets_by_type[entry.type or "unknown"] += 1
                assets.append(ExternalAsset(
                    external_id=entry.id, asset_type=entry.type or "unknown", name=entry.name,
                    parent_external_id=entry.asset_ancestor, location=entry.location or None,
                    metadata={"kind": "program"} if entry.type == PROGRAM_TYPE else None))
            child_loc = " / ".join(p for p in (entry.location, entry.name or "") if p)
            for kid in kids:
                if _is_container(kid):
                    if kid.type == GRAPHIC_TYPE:
                        rep.skipped["graphic"] += 1   # drawings are never expanded
                    elif entry.depth + 1 > cfg.max_depth:
                        rep.incomplete_reasons[DEPTH_CAP] += 1
                    else:
                        self._raw_parent[kid.id] = entry.id
                        queue.append(Frontier(kid.id, kid.name, kid.type, entry.depth + 1,
                                              entry.id if is_asset else entry.asset_ancestor, child_loc))
                elif kind_of(kid.id) == ALARM_PREFIX:
                    rep.skipped["alarm"] += 1
                elif kind_of(kid.id) == HISTORY_PREFIX:
                    rep.skipped["history"] += 1
                elif not _is_value(kid):
                    rep.skipped["other"] += 1
        return nodes

    # -- raw tree ---------------------------------------------------------------------
    def discover_nodes(self, cursor: str | None, limit: int) -> tuple[tuple[ExternalNode, ...], str | None, bool]:
        """The same walk, paged by containers: one call lists at most ``limit`` of them. The queue stays in memory and the
        cursor only names it, so it is good for one next page of this walk in this object; anything else (a restart, a newer
        walk, an already used cursor) raises ``InvalidCursor``. A call that raises changes neither queue nor tree, so the
        same cursor can be sent again."""
        with self._lock:
            if cursor is None:
                queue, walk, page, nodes = self._new_walk(), uuid.uuid4().hex, 0, 0
            else:
                if self._pending is None or cursor != self._pending[0]:
                    raise InvalidCursor("cursor does not belong to the walk in progress; start the walk again")
                _, walk, page, pending, nodes = self._pending
                queue = deque(pending)
            cfg, rep = self.config, self.report
            start, listed, began = len(self.raw_nodes), 0, self._clock()
            try:
                while queue and listed < limit:
                    if nodes >= cfg.max_nodes:
                        rep.incomplete_reasons[NODE_CAP] = max(rep.incomplete_reasons[NODE_CAP], 1)
                        queue.clear()
                        break
                    take = min(cfg.container_batch, limit - listed, len(queue))
                    nodes += self._step(queue, take, [])
                    listed += take
                    if self._clock() - began >= NODE_CALL_SECONDS:
                        break
            except BaseException:
                del self.raw_nodes[start:]
                raise
            rep.nodes_seen = max(rep.nodes_seen, nodes)
            token = f"nodes:{walk}:{page + 1}" if queue else None
            self._pending = (token, walk, page + 1, tuple(queue), nodes) if token else None
            return tuple(self.raw_nodes[start:]), token, rep.complete

    # -- points -------------------------------------------------------------------------
    def discover_points(self, asset_id: str, cursor: str | None, limit: int) -> tuple[tuple[ExternalPoint, ...], str | None, bool]:
        with self._lock:
            return self._discover_points(asset_id, cursor, limit)

    def _discover_points(self, asset_id: str, cursor: str | None, limit: int) -> tuple[tuple[ExternalPoint, ...], str | None, bool]:
        rep = self.report
        offset = _decode_offset(cursor)
        complete = True
        values = self._values.get(asset_id)
        if values is None:
            if kind_of(asset_id) != CONTAINER_PREFIX:
                raise DiscoveryError("asset id is not a container id")
            children, failed = self._list([asset_id])
            if asset_id in failed:
                rep.incomplete_reasons[failed[asset_id]] += 1
                return (), None, False
            values = tuple(k for k in children[asset_id] if _is_value(k))
            self._values[asset_id] = values
        chunk = values[offset:offset + limit]
        details: dict[str, EwsItem] = {}
        for start in range(0, len(chunk), ITEM_BATCH):
            ids = [v.id for v in chunk[start:start + ITEM_BATCH]]
            items, errors, cut = self._paged("GetItems", self.client.get_items, ids)
            details.update({i.id: i for i in items})
            self._note_all(errors, "GetItems", ids, items, "items")
            if cut:
                rep.incomplete_reasons[PAGING_CUT] += 1
                complete = False
            for err in [e for e in errors if e.code == "TIMEOUT"]:
                rep.retries += 1  # one retry, alone; it almost never recovers
                again, _errs, _cut = self._paged("GetItems", self.client.get_items, [err.id])
                self._note_all(_errs, "GetItems", [err.id], again, "items_retry")
                details.update({i.id: i for i in again})
            for vid in ids:
                if vid not in details:  # the point is still emitted from its listing, but flagged
                    rep.incomplete_reasons[POINT_DETAIL_MISSING] += 1
                    complete = False
        points = []
        for listed in chunk:
            item = details.get(listed.id, listed)
            data_type = DATA_TYPES.get((listed.type or item.type or "").lower(), "unknown")
            meta: dict[str, Any] = {}
            if item.description:
                meta["description"] = item.description
            if item.enum_id:
                meta["enum_id"] = item.enum_id
            points.append(ExternalPoint(external_id=listed.id, asset_external_id=asset_id, data_type=data_type,
                                        name=listed.name or item.name, unit=item.unit, metadata=meta or None))
            rep.points_by_data_type[data_type] += 1
        next_offset = offset + limit
        token = _encode_offset(next_offset) if next_offset < len(values) else None
        return tuple(points), token, complete


def _encode_offset(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"v": 1, "o": offset}).encode()).decode("ascii")


def _decode_offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        body = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        if isinstance(body, dict) and body.get("v") == 1 and isinstance(body.get("o"), int) and 0 <= body["o"] <= 10_000_000:
            return body["o"]
    except (ValueError, binascii.Error, UnicodeError, AttributeError):
        pass
    raise InvalidCursor("cursor is malformed")
