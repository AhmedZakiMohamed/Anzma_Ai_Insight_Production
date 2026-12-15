"""Production ``CoverageProvider`` (Task 4 / D12; ADR-0001 open question g).

Nothing in Core records that a connector retrieved *everything* for a period, so completeness can only come from an
explicit, auditable attestation made by trusted server-side code or an operator. This module turns such attestations
into the ``CoverageProvider`` callable that ``doors.after_hours``, ``devices.offline_frequency`` and
``maintenance.candidates`` already accept. One provider serves all three tools: the returned objects are
``SourceCoverage`` instances (the shared contract) that also carry ``supports_history_telemetry`` (the extra fact
``maintenance.candidates`` needs).

Fail-closed by construction
---------------------------
* No attestation for a (building, source) pair -> that source is simply absent from the answer, so every tool reports
  ``COMPLETION_NOT_CONFIRMED`` / ``PARTIAL``. An empty store (the default) therefore confirms nothing.
* An attestation never widens itself: the tools still compare ``covered_from`` / ``covered_to`` with the requested
  window. Coverage that does not span the whole period is "not confirmed".
* An attestation that claims to have read the future (``covered_to`` or ``attested_at`` later than now + skew) is
  ignored rather than trusted.
* The provider is read-only and deterministic for a given store and clock. It is wiring: it is never a tool argument,
  so neither the model nor an API caller can assert completeness.

What is NOT here: the write path. A real connector sync that proves "every page retrieved" must record an attestation
(see KNOWN_ISSUES.md, "Coverage attestations have no automatic writer"). Until then attestations come from the JSON
file named by ``ANZMA_COVERAGE_ATTESTATIONS_FILE``, written by a named person who takes responsibility for them.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Protocol, Sequence

from app.boxes.config.api import COVERAGE_FILE_ENV, config_box  # noqa: F401  (name re-exported)
from app.boxes.analytics.impl.tools.coverage import SourceCoverage

MAX_FUTURE_SKEW = timedelta(minutes=5)


class CoverageConfigError(ValueError):
    """A coverage attestation (or the file holding them) is malformed. Raised at wiring time, never per request."""


def _aware(value, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CoverageConfigError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CoverageConfigError(f"{name} must be a non-empty string")
    return value


@dataclass(frozen=True)
class AttestedSourceCoverage(SourceCoverage):
    """``SourceCoverage`` plus the telemetry-history fact maintenance scoring needs. Safe wherever a
    ``SourceCoverage`` is read, because the base-class attributes are unchanged."""
    supports_history_telemetry: bool = False


@dataclass(frozen=True)
class CoverageAttestation:
    """One accountable statement: "for this building and source, event/telemetry history is complete from X to Y"."""
    building_code: str
    source_code: str
    supports_history_events: bool
    supports_history_telemetry: bool
    retrieval_confirmed_complete: bool
    covered_from: datetime
    covered_to: datetime
    data_as_of: datetime | None        # last observation actually retrieved; None = unknown (never invented)
    attested_by: str                   # a named person or system, never blank
    attested_at: datetime
    reference: str                     # ticket / run id / report that supports the statement

    def __post_init__(self):
        for name in ("building_code", "source_code", "attested_by", "reference"):
            _text(getattr(self, name), name)
        for name in ("supports_history_events", "supports_history_telemetry", "retrieval_confirmed_complete"):
            if not isinstance(getattr(self, name), bool):
                raise CoverageConfigError(f"{name} must be a boolean")
        object.__setattr__(self, "covered_from", _aware(self.covered_from, "covered_from"))
        object.__setattr__(self, "covered_to", _aware(self.covered_to, "covered_to"))
        object.__setattr__(self, "attested_at", _aware(self.attested_at, "attested_at"))
        if self.data_as_of is not None:
            object.__setattr__(self, "data_as_of", _aware(self.data_as_of, "data_as_of"))
        if self.covered_from >= self.covered_to:
            raise CoverageConfigError("covered_from must be before covered_to")
        if self.data_as_of is not None and self.data_as_of > self.covered_to:
            raise CoverageConfigError("data_as_of cannot be later than covered_to")


class CoverageStore(Protocol):
    def attestations(self, building_code: str, source_codes: Sequence[str]) -> Mapping[str, CoverageAttestation]: ...


class StaticCoverageStore:
    """In-memory store over a fixed set of attestations. An empty store confirms nothing."""

    def __init__(self, attestations: Iterable[CoverageAttestation] = ()):
        self._by_key: dict[tuple[str, str], CoverageAttestation] = {}
        for item in attestations:
            if not isinstance(item, CoverageAttestation):
                raise CoverageConfigError("attestations must be CoverageAttestation objects")
            key = (item.building_code, item.source_code)
            if key in self._by_key:
                raise CoverageConfigError(f"duplicate attestation for building {key[0]!r} source {key[1]!r}")
            self._by_key[key] = item

    def __len__(self) -> int:
        return len(self._by_key)

    def attestations(self, building_code: str, source_codes: Sequence[str]) -> Mapping[str, CoverageAttestation]:
        return {code: self._by_key[(building_code, code)] for code in source_codes if (building_code, code) in self._by_key}


class AttestedCoverageProvider:
    """``CoverageProvider`` (building_code, start_utc, end_utc_exclusive, source_codes) -> {source_code: coverage}."""

    def __init__(self, store: CoverageStore, *, clock: Callable[[], datetime] | None = None,
                 max_future_skew: timedelta = MAX_FUTURE_SKEW):
        self._store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._skew = max_future_skew

    def __call__(self, building_code: str, start_utc: datetime, end_utc: datetime,
                 source_codes: Sequence[str]) -> dict[str, AttestedSourceCoverage]:
        codes = tuple(source_codes)
        if not codes:
            return {}
        horizon = self._clock() + self._skew
        found = self._store.attestations(building_code, codes)
        out: dict[str, AttestedSourceCoverage] = {}
        for code in codes:
            item = found.get(code)
            if item is None or item.building_code != building_code or item.source_code != code:
                continue                                   # no (or foreign) attestation: unconfirmed
            if item.covered_to > horizon or item.attested_at > horizon:
                continue                                   # claims to have read the future: not trusted
            out[code] = AttestedSourceCoverage(
                code, item.supports_history_events, item.retrieval_confirmed_complete, item.covered_from,
                item.covered_to, item.data_as_of, item.supports_history_telemetry)
        return out


_FIELDS = frozenset(CoverageAttestation.__dataclass_fields__)
_TIMESTAMPS = ("covered_from", "covered_to", "data_as_of", "attested_at")


def _parse_attestation(raw: object, index: int) -> CoverageAttestation:
    if not isinstance(raw, dict):
        raise CoverageConfigError(f"attestation #{index} must be an object")
    unknown, missing = set(raw) - _FIELDS, _FIELDS - set(raw)
    if unknown or missing:
        raise CoverageConfigError(f"attestation #{index}: unknown={sorted(unknown)} missing={sorted(missing)}")
    values = dict(raw)
    for name in _TIMESTAMPS:
        if values[name] is None and name == "data_as_of":
            continue
        if not isinstance(values[name], str):
            raise CoverageConfigError(f"attestation #{index}: {name} must be an ISO-8601 string with an offset")
        try:
            values[name] = datetime.fromisoformat(values[name])
        except ValueError:
            raise CoverageConfigError(f"attestation #{index}: {name} is not a valid ISO-8601 timestamp") from None
    try:
        return CoverageAttestation(**values)
    except CoverageConfigError as exc:
        raise CoverageConfigError(f"attestation #{index}: {exc}") from None


def load_attestations(path: str | os.PathLike) -> StaticCoverageStore:
    """Strictly parse ``{"attestations": [ {...}, ... ]}``. Any problem raises ``CoverageConfigError``."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CoverageConfigError(f"cannot read coverage attestations: {type(exc).__name__}") from None
    if not isinstance(document, dict) or set(document) != {"attestations"} or not isinstance(document["attestations"], list):
        raise CoverageConfigError('coverage attestation file must be {"attestations": [...]}')
    return StaticCoverageStore(_parse_attestation(item, i) for i, item in enumerate(document["attestations"]))


def coverage_provider_from_environment(environ: Mapping[str, str] | None = None, *,
                                       clock: Callable[[], datetime] | None = None) -> AttestedCoverageProvider:
    """The production provider. ``ANZMA_COVERAGE_ATTESTATIONS_FILE`` unset -> empty store -> nothing is confirmed
    (every result stays PARTIAL). Set but unreadable or malformed -> ``CoverageConfigError`` (a typo must not
    silently downgrade or, worse, upgrade completeness)."""
    return coverage_provider_from_file(config_box().coverage_attestations_file(environ), clock=clock)


def coverage_provider_from_file(path: str, *, clock: Callable[[], datetime] | None = None) -> AttestedCoverageProvider:
    """Same provider from an already-read setting (the Container's ``settings.analytics``); "" -> empty store."""
    store = load_attestations(path) if path else StaticCoverageStore()
    return AttestedCoverageProvider(store, clock=clock)
