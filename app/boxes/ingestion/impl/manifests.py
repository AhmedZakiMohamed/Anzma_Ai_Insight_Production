"""Core side of the adapter manifest registry (G2): the ``connector-manifest/1.0`` shape check and the registration step.

Core owns its own copy of the shape rules (it must not import ``connectors``; ``tests/contract/ingestion/test_manifest_contract.py``
proves this validator accepts exactly what ``connectors/sdk`` accepts for the packaged manifests). Every value is pattern-limited, so
a manifest cannot carry free text or a secret. No SQL here: the rows are written by the DB box.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from app.boxes.db import api as db_api
from app.boxes.ingestion.errors import IngestionError

API_CONTRACT = "connector-manifest/1.0"
FIELDS = frozenset({"id", "version", "api_contract", "vendor", "supported_domains", "capabilities", "authentication_modes",
                    "pagination_style", "freshness_model", "minimum_core_version"})
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,127}")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_CAPABILITY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_TOKEN = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_LISTS = {"supported_domains": (32, _TOKEN), "capabilities": (64, _CAPABILITY), "authentication_modes": (16, _TOKEN)}


def _bad(message: str) -> None:
    raise IngestionError(422, "MANIFEST_INVALID", message)   # the message names a field, never a value


def validate_manifest(body: Any) -> dict[str, Any]:
    """The manifest in canonical form (lists as lists), or IngestionError 422 MANIFEST_INVALID."""
    if not isinstance(body, Mapping):
        _bad("the manifest must be an object")
    missing, extra = FIELDS - set(body), set(body) - FIELDS
    if missing or extra:
        _bad(f"manifest fields mismatch; missing={sorted(missing)}, unknown_count={len(extra)}")
    doc = dict(body)
    if not isinstance(doc["id"], str) or not _ID.fullmatch(doc["id"]):
        _bad("id must be a lowercase stable connector identifier")
    for name in ("version", "minimum_core_version"):
        if not isinstance(doc[name], str) or not _VERSION.fullmatch(doc[name]):
            _bad(f"{name} must use MAJOR.MINOR.PATCH")
    if doc["api_contract"] != API_CONTRACT:
        _bad(f"api_contract must be {API_CONTRACT}")
    if not isinstance(doc["vendor"], str) or not 1 <= len(doc["vendor"].strip()) <= 80 or not doc["vendor"].isprintable():
        _bad("vendor must be a short printable string")
    if doc["pagination_style"] not in {"cursor", "offset", "none"}:
        _bad("pagination_style must be cursor, offset, or none")
    if not isinstance(doc["freshness_model"], str) or not _TOKEN.fullmatch(doc["freshness_model"]):
        _bad("freshness_model must be a short lowercase token")
    for name, (limit, pattern) in _LISTS.items():
        items = doc[name]
        if (not isinstance(items, (list, tuple)) or len(items) > limit or len(set(items)) != len(items)
                or not all(isinstance(i, str) and pattern.fullmatch(i) for i in items)):
            _bad(f"{name} must be a list of at most {limit} unique valid names")
        doc[name] = list(items)
    return doc


def register(cur, body: Any, source_id: int | None) -> tuple[dict[str, Any], bool]:
    """Validate and store one manifest on the caller's cursor (the caller commits). Returns (stored row, replay).
    409 MANIFEST_VERSION_CONFLICT when the same (id, version) holds a different document."""
    doc = validate_manifest(body)
    outcome = db_api.register_manifest_row(cur, doc, source_id)
    if outcome == "conflict":
        raise IngestionError(409, "MANIFEST_VERSION_CONFLICT",
                             "A different manifest is already registered for this adapter id and version; raise the version.")
    return db_api.get_manifest_row(cur, doc["id"], doc["version"]), outcome == "replay"


def view(row: dict[str, Any]) -> dict[str, Any]:
    """The wire view of a stored manifest: the validated document plus when it was registered."""
    registered = row["registered_at"]
    return {**row["manifest"],
            "registered_at": registered.isoformat().replace("+00:00", "Z") if hasattr(registered, "isoformat") else registered}
