"""Opt-in error diagnostics for EBO discovery (T0). Separate from the InventorySnapshot contract.

Records every per-id ErrorResult the server returns: the ACTUAL id, code, the classifier's relation, the request
ordinal (1-based, over all requests of the run) and the operation. Ids are site-sensitive, so they exist ONLY in the
local file written by ``write_private_json`` (atomic, mode 0600). Nothing here is ever printed; the CLI prints counts
keyed by operation, code and relation label only. Recording is passive: it sends no request, changes no count and no
completeness rule.
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .client import EwsResult

FORMAT = "ebo-ews-error-diagnostics/1"
MAX_RECORDS = 20000
MAX_REQUESTS = 20000


@dataclass(frozen=True)
class ErrorRecord:
    ordinal: int          # 1-based request number within the run; 0 if the origin could not be determined
    operation: str        # GetContainerItems / GetItems
    phase: str            # root_probe | listing | retry | items | items_retry
    id: str               # SENSITIVE: the id exactly as the server returned it
    code: str
    relation: str         # classifier label "<prefix>:<relation>", or "requested_id" when the id was one we asked for
    batch_size: int       # how many ids were in the request that produced it
    pattern: str          # redacted word shape of the vendor message


def request_entry(ordinal: int, operation: str, args: tuple, result: Any, outcome: str, seconds: float) -> dict[str, Any]:
    """One row of the request ledger. ``requested_ids`` is SENSITIVE (file only). Only counts are kept of the response:
    no item id, no name, and nothing from GetWebServiceInformation (it can carry the server name)."""
    ids = list(args[0]) if args and isinstance(args[0], (list, tuple)) else []
    res = result if isinstance(result, EwsResult) else EwsResult()  # info calls return a mapping: counts stay zero
    items, errors = res.items, res.errors
    prefix = lambda i: i[:2] if len(i) >= 3 and i[2] == "/" and i[:2].isdigit() else "x"  # noqa: E731
    return {"ordinal": ordinal, "operation": operation, "requested_ids": ids,
            "continuation_page": len(args) > 1 and args[1] is not None, "outcome": outcome, "seconds": round(seconds, 3),
            "items_returned": len(items), "items_by_prefix": dict(Counter(prefix(i.id) for i in items)),
            "errors_returned": len(errors), "errors_by_code": dict(Counter(e.code for e in errors)),
            "errors_for_requested_ids": sum(1 for e in errors if e.id in ids),
            "more_data_ref_present": bool(res.more_data_ref)}


class DiagnosticRecorder:
    def __init__(self) -> None:
        self.records: list[ErrorRecord] = []
        self.dropped = 0
        self.requests: list[dict[str, Any]] = []   # the request ledger, one row per request sent
        self.requests_dropped = 0

    def clear(self) -> None:
        self.records.clear()
        self.requests.clear()
        self.dropped = self.requests_dropped = 0

    def add_request(self, entry: dict[str, Any]) -> None:
        if len(self.requests) >= MAX_REQUESTS:
            self.requests_dropped += 1
        else:
            self.requests.append(entry)

    def add(self, record: ErrorRecord) -> None:
        if len(self.records) >= MAX_RECORDS:
            self.dropped += 1
        else:
            self.records.append(record)

    def summary(self) -> dict[str, dict[str, int]]:
        """Counts only; safe to print after key sanitising."""
        return {"by_operation": dict(Counter(r.operation for r in self.records)),
                "by_code": dict(Counter(r.code for r in self.records)),
                "by_relation": dict(Counter(r.relation for r in self.records)),
                "by_phase": dict(Counter(r.phase for r in self.records))}

    def as_document(self) -> dict[str, Any]:
        return {"format": FORMAT, "sensitive": True,
                "note": "Contains real ids from the source system. Keep local; never commit or share.",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "records_dropped": self.dropped, "summary": self.summary(),
                "records": [asdict(r) for r in self.records],
                "requests_dropped": self.requests_dropped, "requests": self.requests}


def write_private_json(document: dict[str, Any], out: Path) -> None:
    """Atomic write: fresh 0600 temp file in the same directory, then rename over ``out``. A loose pre-existing file is
    replaced, so the result is always 0600; a failed write leaves the old file (if any) untouched."""
    import json
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
