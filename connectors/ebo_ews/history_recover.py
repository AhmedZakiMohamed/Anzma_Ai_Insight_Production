"""Recover the identity of the single history item that discovery counted but did not keep (request ordinal 12).

Plan: take the container ids that discovery really requested in ONE first-page GetContainerItems request (from the local request
ledger), ask the same read-only operation for exactly those ids once, and keep only the ``HistoryItem`` fields the verified WSDL
defines (Id, Name, Type, Unit, ValueItemId) in a NEW local 0600 file. Nothing is guessed or reconstructed: if the ledger does not hold
the container ids, planning refuses.

Offline by construction here: planning reads a local file; ``run_recovery`` talks only to the client it is given (tests use fakes).
The live call needs a separate explicit approval from Ahmed Zaki. It never calls GetHistory, never contacts Core, and writes no raw
response: ValueItems, AlarmItems and everything else in the reply are discarded.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from .client import AuthenticationFailed, EwsError, EwsSchemaMismatch, EwsTimeout, _error_code
from .diagnostics import write_private_json
from .ops_probe import HISTORY_PREFIX, ensure_local_out
from .ops_request import MAX_RESPONSE_BYTES, RETRY_PAUSE_SECONDS
from .probe import ProbeError, load_document
from .wire import WireShapeError, _lower, _list, _text

FORMAT = "ebo-ews-history-item-recovery/1"
MAX_CONTAINERS = 5
NOTE = ("Contains real ids and names from the source system. Keep local; never commit or share; never sent to Core. "
        "Recovered identity only: it is not a mapping and approves nothing.")


SOURCE_IDENTITY_BASIS = "operator_declared_unverified"
SOURCE_IDENTITY_NOTE = ("recovery format /1 records no source_code: the source identity of this pair is the operator's own declaration "
                        "(matched to the approved mapping), not something the saved files prove")
VALUE_PREFIX = "11/"
_SHA256 = re.compile(r"[0-9a-f]{64}")


class RecoveryError(ValueError):
    """The recovery cannot be planned or written. Messages never contain an id."""


@dataclass(frozen=True)
class RecoveryPlan:
    ordinal: int
    container_ids: tuple[str, ...] = field(repr=False)     # SENSITIVE, exactly as discovery requested them
    expected_history_items: int = 0                         # what the ledger says came back under the 03 prefix


@dataclass(frozen=True)
class HistoryItemRecord:
    parent_position: int | None      # 1-based position of the requested container; None if the reply names an unrequested one
    id: str = field(repr=False)
    name: str | None = field(default=None, repr=False)
    type: str | None = None
    unit: str | None = None
    value_item_id: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Extraction:
    items: tuple[HistoryItemRecord, ...]
    containers_returned: int
    errors_by_code: Counter
    more_data_ref_present: bool


class ContainerReader(Protocol):
    def get_container_items_raw(self, ids: list[str]) -> Mapping[str, Any]: ...


# --------------------------------------------------------------------------- planning (local file only)
def plan_from_ledger(diag_path: Path, ordinal: int) -> RecoveryPlan:
    try:
        _records, ledger = load_document(diag_path)
    except ProbeError as exc:
        raise RecoveryError(str(exc)) from None
    row = next((q for q in ledger if q["ordinal"] == ordinal), None)
    if row is None:
        raise RecoveryError("the diagnostics file has no request ledger row for that ordinal")
    if row.get("operation") != "GetContainerItems" or row.get("continuation_page"):
        raise RecoveryError("that ledger row is not a first-page GetContainerItems request")
    ids = tuple(row["requested_ids"])
    if not 1 <= len(ids) <= MAX_CONTAINERS or len(set(ids)) != len(ids):
        raise RecoveryError(f"the ledger row must hold 1 to {MAX_CONTAINERS} distinct container ids")
    if any(not i.startswith("00/") for i in ids):
        raise RecoveryError("every requested id must be a container (00/) id")
    history = int((row.get("items_by_prefix") or {}).get("03", 0) or 0)
    if history < 1:
        raise RecoveryError("the ledger records no history (03) item for that request: nothing to recover")
    return RecoveryPlan(ordinal, ids, history)


def load_recovered_history_id(path: Path, origin: str | None = None) -> str:
    """The ONE recovered history item id, read back from a recovery file written by ``write_recovery``. Refuses a symlink, a wrong
    format, a failed or ambiguous recovery (not exactly one item), an id outside the 03/ family and, when ``origin`` is given, an
    evidence origin that differs from it. Nothing is guessed or defaulted."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise RecoveryError("the recovery file is missing, not a regular file, or too large")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RecoveryError("the recovery file is not valid JSON") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("history_items"), list):
        raise RecoveryError("not a history-item recovery file")
    if (doc.get("counts") or {}).get("outcome") != "ok" or len(doc["history_items"]) != 1:
        raise RecoveryError("the recovery file must record a successful recovery of exactly one history item")
    item_id = doc["history_items"][0].get("id") if isinstance(doc["history_items"][0], dict) else None
    if not isinstance(item_id, str) or not item_id.startswith(HISTORY_PREFIX) or not 0 < len(item_id) <= 1024:
        raise RecoveryError("the recovered id is not a usable history item id")
    if origin is not None and doc.get("evidence_origin") != origin:
        raise RecoveryError("the recovery file's evidence origin differs from --origin; lab and live never cross")
    return item_id


@dataclass(frozen=True)
class HistoryBinding:
    """The ONE accepted pair: history id H (03/, what GetHistory is asked for) -> ValueItemId V (11/, the actual point).
    Built only by ``load_binding`` from a hash-pinned recovery file; ids never appear in repr, messages or evidence."""
    history_id: str = field(repr=False)
    value_item_id: str = field(repr=False)
    origin: str
    source_code: str
    recovery_sha256: str
    source_identity_basis: str = SOURCE_IDENTITY_BASIS


def _exact(value: object, prefix: str) -> str:
    if (not isinstance(value, str) or not value.startswith(prefix) or not 0 < len(value) <= 1024 or value != value.strip()
            or any(ord(c) < 32 for c in value)):
        raise RecoveryError("the recovery file holds an id that is not usable for this binding")
    return value


def load_binding(path: Path, *, origin: str, source_code: str, expected_sha256: str) -> HistoryBinding:
    """Strict H -> V binding from a saved ``ebo-ews-history-item-recovery/1`` file. The bytes are hashed FIRST and compared with the
    operator-pinned SHA-256; any edit changes the hash, so a modified file is refused before it is parsed. Refuses a symlink or
    oversized file, a wrong format, a failed or ambiguous recovery (not exactly one item), ids outside ``03/`` / ``11/``, and an
    evidence origin that differs from ``origin``. The format records no source_code: ``source_code`` is the operator's declaration
    (the caller checks it against the approved mapping) and the binding says so (``source_identity_basis``)."""
    if not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256):
        raise RecoveryError("the pinned recovery SHA-256 must be 64 lowercase hex characters")
    if not isinstance(source_code, str) or not source_code.strip():
        raise RecoveryError("the declared source code is required")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise RecoveryError("the recovery file is missing, not a regular file, or too large")
    try:
        raw = path.read_bytes()
    except OSError:
        raise RecoveryError("the recovery file cannot be read") from None
    digest = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(digest, expected_sha256):
        raise RecoveryError("the recovery file does not match its pinned SHA-256 (modified or the wrong file)")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise RecoveryError("the recovery file is not valid JSON") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("history_items"), list):
        raise RecoveryError("not a history-item recovery file")
    if not isinstance(doc.get("counts"), dict) or doc["counts"].get("outcome") != "ok" or len(doc["history_items"]) != 1 \
            or not isinstance(doc["history_items"][0], dict):
        raise RecoveryError("the recovery file must record a successful recovery of exactly one history item")
    if doc.get("evidence_origin") != origin:
        raise RecoveryError("the recovery file's evidence origin differs from the declared origin; lab and live never cross")
    item = doc["history_items"][0]
    return HistoryBinding(_exact(item.get("id"), HISTORY_PREFIX), _exact(item.get("value_item_id"), VALUE_PREFIX), origin, source_code, digest)


# --------------------------------------------------------------------------- extraction (verified WSDL names only)
def extract(raw: Mapping[str, Any], plan: RecoveryPlan) -> Extraction:
    """GetContainerItemsItems/ContainerItem[]/Items/HistoryItems/HistoryItem[]{Id, Name, Type, Unit, ValueItemId}."""
    if not isinstance(raw, Mapping):
        raise WireShapeError("response is not an object")
    low = _lower(raw)
    position = {cid: n for n, cid in enumerate(plan.container_ids, 1)}
    items: list[HistoryItemRecord] = []
    containers = _list(low.get("getcontaineritemsitems"), "ContainerItem")
    for container in containers:
        c = _lower(container)
        parent = position.get(_text(c.get("id")) or "")
        for h in _list(_lower(c.get("items")).get("historyitems"), "HistoryItem"):
            rec = _lower(h)
            item_id = _text(rec.get("id"))
            if item_id is None:
                raise WireShapeError("a HistoryItem has no Id")
            unit = _text(rec.get("unit"))
            items.append(HistoryItemRecord(parent, item_id, _text(rec.get("name")), _text(rec.get("type")),
                                           None if unit is None or unit.lower() == "none" else unit, _text(rec.get("valueitemid"))))
    errors = Counter(_error_code(_lower(e).get("message")) for e in _list(low.get("getcontaineritemserrorresults"), "ErrorResult"))
    status = _lower(low.get("getcontaineritemsstatus"))
    return Extraction(tuple(items), len(containers), errors, bool(_text(status.get("moredataref"))) and status.get("moredataavailable") is not False)


# --------------------------------------------------------------------------- the single read
@dataclass
class RecoveryOutcome:
    outcome: str
    attempts: int
    seconds: float
    extraction: Extraction | None = None


def run_recovery(client: ContainerReader, plan: RecoveryPlan, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> RecoveryOutcome:
    """One GetContainerItems request for the planned containers. A retry only after a transport timeout (once, after the
    standard pause). No paging follow-up; no retry after an authentication failure, a fault, a schema mismatch or an oversized reply."""
    started = clock()
    for attempt in (1, 2):
        try:
            raw = client.get_container_items_raw(list(plan.container_ids))
        except AuthenticationFailed:
            return RecoveryOutcome("auth_failed", attempt, round(clock() - started, 3))
        except EwsTimeout:
            if attempt == 1:
                sleep(RETRY_PAUSE_SECONDS)
                continue
            return RecoveryOutcome("request_timeout", attempt, round(clock() - started, 3))
        except EwsSchemaMismatch:
            return RecoveryOutcome("request_not_buildable", attempt, round(clock() - started, 3))
        except EwsError as exc:
            return RecoveryOutcome("client_error_" + type(exc).__name__.lower(), attempt, round(clock() - started, 3))
        if len(json.dumps(raw, default=str).encode("utf-8")) > MAX_RESPONSE_BYTES:
            return RecoveryOutcome("response_too_large", attempt, round(clock() - started, 3))
        try:
            return RecoveryOutcome("ok", attempt, round(clock() - started, 3), extract(raw, plan))
        except WireShapeError:
            return RecoveryOutcome("response_shape_unexpected", attempt, round(clock() - started, 3))
    return RecoveryOutcome("request_timeout", 2, round(clock() - started, 3))


# --------------------------------------------------------------------------- output
def summary_counts(plan: RecoveryPlan, outcome: RecoveryOutcome) -> dict[str, Any]:
    ex = outcome.extraction
    return {"outcome": outcome.outcome, "attempts": outcome.attempts, "containers_requested": len(plan.container_ids),
            "history_items_expected_from_ledger": plan.expected_history_items,
            "containers_returned": ex.containers_returned if ex else None, "history_items_found": len(ex.items) if ex else None,
            "with_value_item_id": sum(1 for i in ex.items if i.value_item_id) if ex else None,
            "with_unit": sum(1 for i in ex.items if i.unit) if ex else None,
            "errors_by_code": dict(ex.errors_by_code) if ex else None,
            "more_data_ref_present": ex.more_data_ref_present if ex else None}


def write_recovery(plan: RecoveryPlan, outcome: RecoveryOutcome, out: Path, *, origin: str, base: Path | None = None) -> None:
    """New file only, atomic, 0600, under the git-ignored local_out/. An existing file is never replaced."""
    target = ensure_local_out(out, base)
    if target.exists() or out.is_symlink():
        raise RecoveryError("the output file already exists; use a new file name")
    ex = outcome.extraction
    items = [{"parent_position": i.parent_position, "id": i.id, "name": i.name, "type": i.type, "unit": i.unit,
              "value_item_id": i.value_item_id} for i in (ex.items if ex else ())]
    write_private_json({"format": FORMAT, "sensitive": True, "evidence_origin": origin, "note": NOTE,
                        "source_ledger_ordinal": plan.ordinal, "counts": summary_counts(plan, outcome), "history_items": items}, target)
    os.chmod(target, 0o600)
