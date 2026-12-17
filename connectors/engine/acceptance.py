"""What it means for Core to have accepted a batch, and delivering batches through a sink. Shared by every adapter.

``require_full_acceptance`` moved unchanged from the Reference REST connector (which still exposes the same name).
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from connectors.sdk.errors import ErrorCategory

from .errors import ConnectorError


def require_full_acceptance(result: dict) -> None:
    counts = result.get("counts")
    if not isinstance(counts, dict):
        raise ConnectorError("Core ingestion response omitted record counts", category=ErrorCategory.PROTOCOL)
    rejected = counts.get("rejected")
    if isinstance(rejected, bool) or not isinstance(rejected, int) or rejected < 0:
        raise ConnectorError("Core ingestion response contains invalid rejection counts", category=ErrorCategory.PROTOCOL)
    if rejected:
        batch_id = result.get("batch_id", "unknown")
        raise ConnectorError(f"Core rejected {rejected} record(s) in batch {batch_id}; source sync is incomplete", category=ErrorCategory.CORE_REJECTED)
    if result.get("status") not in {"ACCEPTED", "PARTIAL", "QUEUED"}:
        raise ConnectorError("Core ingestion response has an unexpected batch status", category=ErrorCategory.PROTOCOL)


def deliver_batches(sink: Any, batches: Iterable[Mapping[str, Any]]) -> int:
    """Submit each batch through the Core sink and require full acceptance of each. Returns the number delivered."""
    sent = 0
    for batch in batches:
        require_full_acceptance(dict(sink.submit(batch)))
        sent += 1
    return sent
