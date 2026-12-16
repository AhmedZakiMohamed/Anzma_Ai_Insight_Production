"""Offline runner (T4.1): a SAVED GetValues / GetHistory response -> approved mapping -> pipeline -> local output files.

LOCAL ONLY. This module imports no HTTP, SOAP or socket code and no Core code; it reads two local files and (only on request)
writes local files. It never contacts EBO or Core and nothing it writes is sent anywhere.

Input response file (JSON, at most 2 MiB): either the bare response object (the shape ``wire`` parses: the operation's
``<Op>Items`` / ``<Op>ErrorResults`` / ``<Op>ResponseStatus`` members) or an ``ops-probe`` result file, from which the single
``ok`` row of the chosen operation is taken. Raw SOAP XML is NOT read here. GetAlarmEvents is disabled in this phase: there is no
alarm filter or event-time policy to apply, and none is defaulted.

Every guard of the pipeline applies unchanged: approved mapping (exact content digest, approver Ahmed Zaki), the mapping's own
evidence origin and source code, nothing invented, ``retrieved_at`` (supplied explicitly, never ``now``) kept as metadata only.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import mapping as site_mapping
from . import history_recover, pipeline
from .diagnostics import write_private_json
from .ops_probe import ensure_local_out
from .ops_request import MAX_RESPONSE_BYTES

SUPPORTED = ("GetValues", "GetHistory")
OUTPUT_NAMES = ("batches.json", "records.json", "evidence.json", "run.json")
FORMATS = {"batches.json": "ebo-ews-core-batches/1", "records.json": "ebo-ews-normalized-records/1",
           "evidence.json": "ebo-ews-run-evidence/1", "run.json": "ebo-ews-run-summary/1"}
NOT_SENT = "NOT SENT. Built offline from a saved response; a later, separately approved step would have to send it."


class RunnerError(ValueError):
    """Bad input or refused run. Messages never contain ids, values or vendor text."""


@dataclass
class RunReport:
    operation: str
    result: pipeline.PipelineResult
    mapping: site_mapping.SiteMapping
    response_sha256: str
    mapping_sha256: str
    retrieved_at: str
    recovery_sha256: str | None = None


def parse_retrieved_at(text: str) -> datetime:
    """RFC 3339 with an explicit zone ('Z' or an offset). A naive time is refused: it would be a guess."""
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise RunnerError("--retrieved-at must be an RFC 3339 time with a zone, e.g. 2026-12-05T11:05:00Z") from None
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise RunnerError("--retrieved-at must carry a timezone")
    return moment.astimezone(timezone.utc)


def _read_regular(path: Path, what: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise RunnerError(f"the {what} file is missing or is not a regular file")
    if path.stat().st_size > MAX_RESPONSE_BYTES:
        raise RunnerError(f"the {what} file is larger than {MAX_RESPONSE_BYTES} bytes")
    return path.read_bytes()


def load_response(path: Path, operation: str) -> tuple[dict[str, Any], str]:
    """(response object, sha256 of the file bytes)."""
    doc, digest, _meta = load_response_meta(path, operation)
    return doc, digest


def load_response_meta(path: Path, operation: str) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    """(response object, sha256 of the file bytes, probe-row facts). The facts (the request's ids, window and the file's evidence
    origin) exist only when the input is an ops-probe result file; a bare response object carries none (None)."""
    raw = _read_regular(path, "response")
    try:
        doc = json.loads(raw)
    except ValueError:
        raise RunnerError("the response file is not valid JSON") from None
    if not isinstance(doc, dict):
        raise RunnerError("the response file must hold a JSON object")
    if isinstance(doc.get("results"), list) and str(doc.get("format", "")).startswith("ebo-ews-ops-probe-results"):
        rows = [r for r in doc["results"] if isinstance(r, dict) and r.get("operation") == operation and r.get("outcome") == "ok"]
        if len(rows) != 1 or not isinstance(rows[0].get("raw_response"), dict):
            raise RunnerError("the probe result file must hold exactly one successful row for this operation")
        meta = {"request_ids": rows[0].get("request_ids"), "window_start": rows[0].get("window_start"),
                "window_end": rows[0].get("window_end"), "evidence_origin": doc.get("evidence_origin")}
        doc = rows[0]["raw_response"]
        return doc, hashlib.sha256(raw).hexdigest(), meta
    return doc, hashlib.sha256(raw).hexdigest(), None


def _probe_window(meta: dict[str, Any]) -> tuple[datetime, datetime] | None:
    try:
        start, end = (datetime.fromisoformat(str(meta[k]).replace("Z", "+00:00")) for k in ("window_start", "window_end"))
    except (KeyError, ValueError):
        return None
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        return None
    return start, end


def process_file(operation: str, response_path: Path, mapping_path: Path, *, origin: str, source_code: str, retrieved_at: datetime,
                 requested_ids: list[str] | None = None, sent_at: datetime | None = None,
                 new_id: Callable[[], str] | None = None, history_recovery: Path | None = None,
                 recovery_sha256: str | None = None) -> RunReport:
    if operation == "GetAlarmEvents":
        raise RunnerError("GetAlarmEvents is disabled in this phase (no alarm filter or event-time policy is decided)")
    if operation not in SUPPORTED:
        raise RunnerError("operation must be GetValues or GetHistory")
    if origin not in site_mapping.EVIDENCE_ORIGINS:
        raise RunnerError("origin must be lab_restored_backup or live_customer_site")
    if operation == "GetHistory" and (not requested_ids or len(requested_ids) != 1):
        raise RunnerError("GetHistory needs exactly one --requested-id (the item the history was requested for)")
    if (history_recovery is None) != (recovery_sha256 is None):
        raise RunnerError("--history-recovery and --recovery-sha256 go together")
    if history_recovery is not None and operation != "GetHistory":
        raise RunnerError("a history recovery binding applies to GetHistory only")
    mapping_bytes = _read_regular(mapping_path, "mapping")
    mapping = site_mapping.load_mapping(mapping_path)                    # raises MappingError on an invalid file
    response, response_hash, meta = load_response_meta(response_path, operation)
    binding, window, recovery_hash = None, None, None
    if history_recovery is not None:
        try:
            binding = history_recover.load_binding(history_recovery, origin=origin, source_code=source_code, expected_sha256=recovery_sha256)
        except history_recover.RecoveryError as exc:
            raise RunnerError(str(exc)) from None
        recovery_hash = binding.recovery_sha256
        if meta is None:
            raise RunnerError("a history binding needs the ops-probe result file: the request's ids cannot be verified from a bare response")
        if meta["evidence_origin"] != origin:
            raise RunnerError("the probe result file's evidence origin differs from the declared origin; lab and live never cross")
        if meta["request_ids"] != [binding.history_id] or requested_ids != [binding.history_id]:
            raise RunnerError("the probe request was not for exactly the recovered history item")
    if meta is not None:
        window = _probe_window(meta)
    kw: dict[str, Any] = dict(origin=origin, source_code=source_code, retrieved_at=retrieved_at,
                              sent_at=sent_at or datetime.now(timezone.utc))
    if new_id is not None:
        kw["new_id"] = new_id
    try:
        if operation == "GetValues":
            result = pipeline.process_values(response, mapping, requested_ids=requested_ids, **kw)
        else:
            result = pipeline.process_history(response, mapping, requested_id=requested_ids[0], binding=binding, requested_window=window, **kw)
    except (site_mapping.MappingError, pipeline.PipelineError) as exc:   # not approved / digest mismatch / origin mismatch / shape
        raise RunnerError(str(exc)) from None
    return RunReport(operation, result, mapping, response_hash, hashlib.sha256(mapping_bytes).hexdigest(),
                     retrieved_at.strftime("%Y-%m-%dT%H:%M:%SZ"), recovery_hash)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_outputs(report: RunReport, out_dir: Path, base: Path | None = None) -> dict[str, str]:
    """Write four 0600 files under local_out/. Refuses to touch an existing file: a run is never silently replaced.
    ``run.json`` lists the sha256 of the other outputs and of both inputs so the set can be verified later."""
    out_dir = ensure_local_out(out_dir / OUTPUT_NAMES[0], base).parent
    targets = {name: out_dir / name for name in OUTPUT_NAMES}
    if any(p.exists() or p.is_symlink() for p in targets.values()):
        raise RunnerError("the output directory already holds a run; use a new directory")
    res, ev = report.result, report.result.evidence.to_mapping()
    origin, source = report.mapping.origin, report.mapping.source_code
    head = {"sensitive": True, "evidence_origin": origin, "source_code": source, "operation": report.operation,
            "mapping_digest": report.mapping.digest, "note": NOT_SENT}
    write_private_json({"format": FORMATS["batches.json"], **head, "batches": res.batches}, targets["batches.json"])
    write_private_json({"format": FORMATS["records.json"], **head, "records": res.records,
                        "dropped_by_reason": dict(res.dropped)}, targets["records.json"])
    write_private_json({"format": FORMATS["evidence.json"], **head, "evidence": ev}, targets["evidence.json"])
    hashes = {name: _sha256(targets[name]) for name in OUTPUT_NAMES[:3]}
    write_private_json({"format": FORMATS["run.json"], **head, "retrieved_at": report.retrieved_at,
                        "input_sha256": {"response": report.response_sha256, "mapping": report.mapping_sha256,
                                         **({"history_recovery": report.recovery_sha256} if report.recovery_sha256 else {})},
                        "output_sha256": hashes, "counts": {"read": ev["records_read"], "mapped": ev["records_mapped"],
                                                           "batches": len(res.batches), "dropped": sum(res.dropped.values())}},
                       targets["run.json"])
    for p in targets.values():
        os.chmod(p, 0o600)
    return hashes


def verify_outputs(out_dir: Path) -> bool:
    """True when every output file still matches the hashes recorded in run.json."""
    try:
        run = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        return all(_sha256(out_dir / name) == digest for name, digest in run["output_sha256"].items())
    except (OSError, ValueError, KeyError):
        return False
