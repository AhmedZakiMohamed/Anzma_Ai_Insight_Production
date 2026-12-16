"""Shared quality vocabulary (additive), reconciled with Core ingestion 1.0.

Core accepts exactly ``GOOD``, ``UNCERTAIN`` and ``BAD`` (``app/boxes/ingestion/impl/batches.py``). The SDK records
(``TelemetryReading``, ``CanonicalEvent``, ``StateObservation``) default to ``UNKNOWN``: "the source did not say". Core has no
way to store that, and Core treats an OMITTED telemetry quality as GOOD. Therefore:

  * ``UNKNOWN`` is an SDK-level value only. It is never sent to Core and never converted into ``GOOD``.
  * A reading whose quality is ``UNKNOWN`` cannot be ingested; the engine drops and counts it (the existing EBO rule
    ``quality_unmapped``). This is a documented limitation of ingest 1.0, not something this vocabulary works around.
  * A connector must always send an explicit quality; leaving the field out would make Core record GOOD.
"""
from __future__ import annotations

CORE_QUALITIES = ("GOOD", "UNCERTAIN", "BAD")
UNKNOWN = "UNKNOWN"
SDK_QUALITIES = CORE_QUALITIES + (UNKNOWN,)


class QualityNotSendable(ValueError):
    """The quality cannot be represented in ingest 1.0 (UNKNOWN, or outside the vocabulary)."""


def is_sdk_quality(value: object) -> bool:
    return isinstance(value, str) and value in SDK_QUALITIES


def quality_for_core(value: object) -> str | None:
    """The quality to send to Core, or ``None`` when the reading must be dropped. ``UNKNOWN`` is never turned into ``GOOD``."""
    if isinstance(value, str) and value in CORE_QUALITIES:
        return value
    return None


def require_core_quality(value: object) -> str:
    sendable = quality_for_core(value)
    if sendable is None:
        raise QualityNotSendable("quality is not one of GOOD, UNCERTAIN, BAD; an unknown quality is never sent or defaulted to GOOD")
    return sendable
