"""Bounded, read-only operational probe (GetValues / GetHistory / GetAlarmEvents). CODE ONLY: running it needs a separate,
explicit approval from Ahmed Zaki after reviewing this code and the verified WSDL request/response shapes.

Separation: ``ops_request`` builds and validates the requests (pure); ``select_probe_ids`` picks ids by index from a LOCAL
inventory snapshot (no id is typed or printed); ``run_ops_probe`` is the only function that executes, and it executes only
requests that passed validation. Raw responses hold real ids, names, values and alarm text, so they go ONLY to a local
atomic 0600 file under ``local_out/`` (git-ignored); the terminal shows counts. Nothing is parsed, mapped or sent to Core.

Stop conditions (all abort the run): authentication failure (never retried), SOAP fault or HTTP error on an attempt, a request
the WSDL cannot fill (``EwsSchemaMismatch``), a second timeout on an operation, a response above 2 MiB, the request budget.
Only a TRANSPORT timeout is retried (once, after a 5 s pause). A per-id TIMEOUT inside a successful response cannot be told
apart until the response shape is verified, so it is not retried yet.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from .client import AuthenticationFailed, EwsError, EwsSchemaMismatch, EwsTimeout
from .diagnostics import write_private_json
from .ops_request import (MAX_RESPONSE_BYTES, MAX_RETRIES_PER_OPERATION, MAX_SOAP_REQUESTS, RETRY_PAUSE_SECONDS,
                          VALUE_IDS, OpsRequest, validate_requests)

FORMAT = "ebo-ews-ops-probe-results/1"
LOCAL_OUT = Path(__file__).resolve().parents[2] / "local_out"
HISTORY_PREFIX = "03/"  # per the probe plan: a usable history item id starts with 03/ (discovery never lists them, so a candidate is optional)


class OpsProbeError(ValueError):
    """Bad probe selection or output path. Messages never contain an id."""


class OpsReadClient(Protocol):
    def read_raw(self, request: OpsRequest) -> Any: ...


def ensure_local_out(path: Path, base: Path | None = None) -> Path:
    """The result file must live under the git-ignored ``local_out/`` directory and must not be an existing symlink."""
    root = (base or LOCAL_OUT).resolve()
    target = path.resolve()
    if root not in target.parents or path.is_symlink():
        raise OpsProbeError("the probe output file must be a regular file inside local_out/")
    return target


def _under_timeout(point_id: str, timeout_ids: Sequence[str]) -> bool:
    tail = point_id[3:]
    return any(tail == c[3:] or tail.startswith(c[3:] + "/") for c in timeout_ids)


def describe_candidates(points: Sequence[Any], timeout_ids: Sequence[str] = (), per_group: int = 8) -> list[str]:
    """Index, data type and unit class only; never an id or a name. Eligible = not below a TIMEOUT container."""
    groups: dict[tuple[str, bool], list[int]] = {}
    for i, p in enumerate(points):
        if _under_timeout(p.external_id, timeout_ids):
            continue
        groups.setdefault((p.data_type, bool(p.unit)), []).append(i)
    out = [f"index {i}: {t}, {'unit' if u else 'no unit'}" for (t, u), idx in sorted(groups.items()) for i in idx[:per_group]]
    history = [i for i, p in enumerate(points) if p.external_id.startswith(HISTORY_PREFIX)]
    out.append(f"history candidates: {len(history)}" + (" (indexes " + ", ".join(map(str, history[:5])) + ")" if history else ""))
    return out


def select_single_value_id(points: Sequence[Any], index: int, timeout_ids: Sequence[str] = ()) -> str:
    """The ONE value id of the single-point probe: an inventory index of a value item (01/ or 11/), not below a TIMEOUT container."""
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(points):
        raise OpsProbeError("the value index is outside the inventory")
    point_id = points[index].external_id
    if not point_id.startswith(("01/", "11/")):
        raise OpsProbeError("the index is not a value item")
    if _under_timeout(point_id, timeout_ids):
        raise OpsProbeError("the value id lies below a container that timed out in discovery")
    return point_id


def select_probe_ids(points: Sequence[Any], value_indexes: Sequence[int], history_index: int | None,
                     timeout_ids: Sequence[str] = ()) -> tuple[tuple[str, ...], str | None]:
    """(5 value ids, history id or None). Enforces the plan: float, integer and boolean present; at least one with a unit;
    five different assets; none below a TIMEOUT container."""
    if len(value_indexes) != VALUE_IDS or len(set(value_indexes)) != VALUE_IDS:
        raise OpsProbeError(f"give exactly {VALUE_IDS} different value indexes")
    chosen = []
    for i in value_indexes:
        if not isinstance(i, int) or not 0 <= i < len(points):
            raise OpsProbeError("a value index is outside the inventory")
        chosen.append(points[i])
    if {"float", "integer", "boolean"} - {p.data_type for p in chosen}:
        raise OpsProbeError("the value ids must include float, integer and boolean points")
    if not any(p.unit for p in chosen):
        raise OpsProbeError("at least one value id must carry a unit")
    if len({p.asset_external_id for p in chosen}) != VALUE_IDS:
        raise OpsProbeError("the value ids must come from five different assets")
    if any(_under_timeout(p.external_id, timeout_ids) for p in chosen):
        raise OpsProbeError("a value id lies below a container that timed out in discovery")
    history_id = None
    if history_index is not None:
        if not isinstance(history_index, int) or not 0 <= history_index < len(points):
            raise OpsProbeError("the history index is outside the inventory")
        history_id = points[history_index].external_id
        if not history_id.startswith(HISTORY_PREFIX):
            raise OpsProbeError("the history index is not a usable history item")
    return tuple(p.external_id for p in chosen), history_id


def run_ops_probe(client: OpsReadClient, requests: list[OpsRequest], *, sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic) -> list[dict[str, Any]]:
    """Executes validated requests sequentially. Returns result rows (SENSITIVE: they include the raw responses)."""
    validate_requests(requests)
    rows: list[dict[str, Any]] = []

    def row(req: OpsRequest, attempt: int, outcome: str, started: float, **extra: Any) -> dict[str, Any]:
        take = getattr(client, "take_trace", None)
        trace = take() if callable(take) else []            # timing and outcome of each HTTP exchange; no urls, headers, bodies or ids
        total = round(clock() - started, 3)
        if trace:
            extra["http_exchanges"] = trace
            extra["seconds_outside_http"] = round(max(total - sum(t["seconds"] for t in trace), 0.0), 3)
        return {"request_ordinal": len(rows) + 1, "operation": req.operation, "attempt": attempt, "outcome": outcome,
                "seconds": total, "id_count": len(req.ids), "request_ids": list(req.ids),
                "window_start": req.window_start.isoformat() if req.window_start else None,
                "window_end": req.window_end.isoformat() if req.window_end else None, **extra}

    for req in requests:
        for attempt in range(1, MAX_RETRIES_PER_OPERATION + 2):
            if len(rows) >= MAX_SOAP_REQUESTS:
                return rows
            started = clock()
            try:
                raw = client.read_raw(req)
            except AuthenticationFailed:
                rows.append(row(req, attempt, "auth_failed", started))
                return rows                                   # never retried
            except EwsTimeout as exc:
                rows.append(row(req, attempt, "request_timeout", started, timeout_phase=getattr(exc, "phase", None) or "unknown"))
                if attempt <= MAX_RETRIES_PER_OPERATION:
                    sleep(RETRY_PAUSE_SECONDS)
                    continue
                return rows                                   # second timeout: stop
            except EwsSchemaMismatch:
                rows.append(row(req, attempt, "request_not_buildable", started))
                return rows                                   # the WSDL cannot fill the request: stop, never guess
            except EwsError as exc:
                rows.append(row(req, attempt, "client_error_" + type(exc).__name__.lower(), started))
                return rows                                   # SOAP fault / HTTP error: stop
            size = len(json.dumps(raw, default=str).encode("utf-8"))
            if size > MAX_RESPONSE_BYTES:
                rows.append(row(req, attempt, "response_too_large", started, response_bytes=size))
                return rows
            rows.append(row(req, attempt, "ok", started, response_bytes=size, raw_response=raw))
            break
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"requests_sent": len(rows), "by_outcome": dict(Counter(r["outcome"] for r in rows)),
            "by_operation": dict(Counter(r["operation"] for r in rows))}


def _jsonable(value: Any) -> Any:
    """zeep returns datetime objects; a plain JSON dump would crash AFTER the requests were sent. ISO-8601 text survives and is
    read back by ``wire`` (a timezone offset is kept, a naive time stays naive)."""
    return json.loads(json.dumps(value, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o)))


def write_results(rows: list[dict[str, Any]], out: Path, *, origin: str) -> None:
    ensure_local_out(out)
    write_private_json({"format": FORMAT, "sensitive": True, "evidence_origin": origin,
                        "note": "Contains real ids, values and alarm text from the source system. Keep local; never commit or share; never sent to Core.",
                        "results": _jsonable(rows)}, out)
