"""Capped, read-only targeted probes for the EBO error diagnosis (T0, step 2). Separate from discovery and snapshots.

A probe is ONE ``GetContainerItems`` call for ONE id taken from a diagnostic file (``--diagnose-out``), selected by
record index so no id is typed or printed. Hard limits, enforced in code: at most ``MAX_PROBES`` probes, at most one
retry per probe and only after a TIMEOUT, so at most ``MAX_REQUESTS`` requests; no paging follow-up; abort at the first
authentication failure; the client's read-only allowlist still applies. Results hold real ids, so they go only to a
local atomic 0600 file; the terminal shows counts only.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .client import AuthenticationFailed, EwsClient, EwsError, EwsTimeout
from .diagnostics import FORMAT as DIAG_FORMAT

PROBE_FORMAT = "ebo-ews-probe-results/1"
MAX_PROBES = 3
MAX_REQUESTS = 2 * MAX_PROBES
MAX_DIAG_BYTES = 8 * 1024 * 1024
MODES = ("id", "parent")


class ProbeError(ValueError):
    """Bad probe selection or input file. Messages never contain an id."""


@dataclass(frozen=True)
class ProbePlan:
    index: int            # record index in the diagnostic file
    mode: str             # "id": request the error id itself; "parent": request its parent container
    request_id: str       # SENSITIVE
    source_ordinal: int
    source_code: str      # error code of the source record, or "LEDGER" for an ORDINAL@POSITION selection
    selector: str = ""    # the spec as given, e.g. "0:id" or "4@2" (no ids)


def load_records(path: Path) -> list[dict[str, Any]]:
    return load_document(path)[0]


def load_document(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(error records, request ledger rows). Older files without a ledger give an empty ledger."""
    try:
        if path.stat().st_size > MAX_DIAG_BYTES:
            raise ProbeError("diagnostic file is too large")
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ProbeError("could not read the diagnostic file") from None
    if not isinstance(doc, dict) or doc.get("format") != DIAG_FORMAT or not isinstance(doc.get("records"), list):
        raise ProbeError("not an ebo-ews error diagnostics file")
    for r in doc["records"]:
        if not (isinstance(r, dict) and isinstance(r.get("id"), str) and 0 < len(r["id"]) <= 1024
                and isinstance(r.get("code"), str) and isinstance(r.get("ordinal"), int)):
            raise ProbeError("diagnostic file has a malformed record")
    ledger = doc.get("requests", [])
    if not isinstance(ledger, list) or not all(
            isinstance(q, dict) and isinstance(q.get("ordinal"), int) and isinstance(q.get("requested_ids"), list)
            and all(isinstance(i, str) and 0 < len(i) <= 1024 for i in q["requested_ids"]) for q in ledger):
        raise ProbeError("diagnostic file has a malformed request ledger")
    return doc["records"], ledger


def describe_ranges(records: list[dict[str, Any]]) -> list[str]:
    """Index ranges per (ordinal, code): enough to choose a probe without seeing any id."""
    runs: list[list[Any]] = []
    for i, r in enumerate(records):
        key = (r["ordinal"], r["code"])
        if runs and runs[-1][0] == key and runs[-1][2] == i - 1:
            runs[-1][2] = i
        else:
            runs.append([key, i, i])
    return [f"ordinal {k[0]} {k[1]}: record index {a}-{b} ({b - a + 1})" for k, a, b in runs]


def describe_ledger(ledger: list[dict[str, Any]]) -> list[str]:
    """Container requests that carried errors, as counts only: pick ORDINAL@POSITION from these."""
    return [f"ledger ordinal {q['ordinal']}: {len(q['requested_ids'])} requested id(s) (positions 1-{len(q['requested_ids'])}), "
            f"{q.get('errors_returned', 0)} error(s) returned"
            for q in ledger if q.get("operation") == "GetContainerItems" and not q.get("continuation_page") and q.get("errors_returned")]


_LEDGER_SPEC = re.compile(r"(\d+)@([1-9]\d*)")

def parse_spec(spec: str) -> tuple[int, str]:  # INDEX:id|parent only; ORDINAL@POSITION is handled in build_plan
    index, _, mode = spec.partition(":")
    if not index.isdigit() or mode not in MODES:
        raise ProbeError("probe must look like INDEX:id, INDEX:parent or ORDINAL@POSITION")
    return int(index), mode


def build_plan(records: list[dict[str, Any]], specs: list[str], ledger: list[dict[str, Any]] | None = None) -> list[ProbePlan]:
    if not specs:
        raise ProbeError("give at least one --probe INDEX:id|parent")
    if len(specs) > MAX_PROBES:
        raise ProbeError(f"at most {MAX_PROBES} probes are allowed")
    plans: list[ProbePlan] = []
    for spec in specs:
        ledger_spec = _LEDGER_SPEC.fullmatch(spec)
        if ledger_spec:
            ordinal, position = int(ledger_spec[1]), int(ledger_spec[2])
            row = next((q for q in (ledger or []) if q["ordinal"] == ordinal), None)
            if row is None:
                raise ProbeError("no request ledger row for that ordinal (was the file written with a ledger?)")
            if row.get("operation") != "GetContainerItems" or row.get("continuation_page"):
                raise ProbeError("that ledger row is not a first-page GetContainerItems request")
            if position > len(row["requested_ids"]):
                raise ProbeError("position is outside that request's requested ids")
            target = row["requested_ids"][position - 1]
            if not target.startswith("00/"):
                raise ProbeError("only container (00/) ids can be probed")
            plans.append(ProbePlan(-1, "id", target, ordinal, "LEDGER", spec))
            continue
        index, mode = parse_spec(spec)
        if index >= len(records):
            raise ProbeError("probe index is outside the diagnostic file")
        rec = records[index]
        eid = rec["id"]
        if mode == "id":
            if not eid.startswith("00/"):
                raise ProbeError("id mode needs a container (00/) id; use :parent for other ids")
            target = eid
        else:
            segments = eid.split("/")[1:]
            if len(segments) < 2:
                raise ProbeError("this id has no parent container")
            target = "00/" + "/".join(segments[:-1])
        plans.append(ProbePlan(index, mode, target, rec["ordinal"], rec["code"], spec))
    if len({p.request_id for p in plans}) != len(plans):
        raise ProbeError("two probes would request the same id")
    return plans


def _kind(item_id: str) -> str:
    return item_id[:2] if len(item_id) >= 3 and item_id[2] == "/" and item_id[:2].isdigit() else "x"


def _relation(err_id: str, request_id: str) -> str:
    if err_id == request_id:
        return "requested_id"
    segs, req = err_id[2:].split("/"), request_id[2:].split("/")
    return "child_of_requested" if segs[:-1] == req else "other"


def _attempt(client: EwsClient, plan: ProbePlan, ordinal: int, attempt: int, clock: Callable[[], float]) -> dict[str, Any]:
    rec: dict[str, Any] = {"request_ordinal": ordinal, "probe_index": plan.index, "attempt": attempt,
                           "source_ordinal": plan.source_ordinal, "source_code": plan.source_code, "mode": plan.mode, "selector": plan.selector,
                           "operation": "GetContainerItems", "request_id": plan.request_id}
    started = clock()

    def trace() -> dict[str, Any]:
        """Timing and outcome of each HTTP exchange of this attempt (no urls, headers, bodies or ids), when the client records them."""
        take = getattr(client, "take_trace", None)
        exchanges = take() if callable(take) else []
        return {"http_exchanges": exchanges} if exchanges else {}

    try:
        result = client.get_container_items([plan.request_id])
    except AuthenticationFailed:
        rec.update(outcome="auth_failed", seconds=round(clock() - started, 3), **trace())
        return rec
    except EwsTimeout as exc:
        rec.update(outcome="request_timeout", seconds=round(clock() - started, 3), timeout_phase=getattr(exc, "phase", None) or "unknown", **trace())
        return rec
    except EwsError as exc:
        rec.update(outcome="client_error_" + type(exc).__name__.lower(), seconds=round(clock() - started, 3), **trace())
        return rec
    errors = [{"id": e.id, "code": e.code, "relation": _relation(e.id, plan.request_id), "pattern": e.pattern} for e in result.errors]
    own = next((e["code"] for e in errors if e["relation"] == "requested_id"), None)
    outcome = ("error_" + own.lower()) if own else ("ok_with_items" if result.items else "ok_empty")
    rec.update(outcome=outcome, seconds=round(clock() - started, 3), items_returned=len(result.items),
               items_by_prefix=dict(Counter(_kind(i.id) for i in result.items)), errors=errors,
               stray_errors=sum(1 for e in errors if e["relation"] != "requested_id"), more_data_ref_present=bool(result.more_data_ref), **trace())
    return rec


def run_probes(client: EwsClient, plans: list[ProbePlan], *, request_delay: float = 0.0,
               sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> list[dict[str, Any]]:
    if len(plans) > MAX_PROBES:
        raise ProbeError(f"at most {MAX_PROBES} probes are allowed")
    out: list[dict[str, Any]] = []
    for plan in plans:
        for attempt in (1, 2):
            if len(out) >= MAX_REQUESTS:
                return out
            if out and request_delay:
                sleep(request_delay)
            rec = _attempt(client, plan, len(out) + 1, attempt, clock)
            out.append(rec)
            if rec["outcome"] == "auth_failed":
                return out  # never retried, no further probes
            if rec["outcome"] not in ("error_timeout", "request_timeout"):
                break  # the single retry is only for a TIMEOUT
    return out


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    return {"requests_sent": len(results), "by_outcome": dict(Counter(r["outcome"] for r in results)),
            "items_returned": sum(r.get("items_returned", 0) for r in results),
            "stray_errors": sum(r.get("stray_errors", 0) for r in results)}
