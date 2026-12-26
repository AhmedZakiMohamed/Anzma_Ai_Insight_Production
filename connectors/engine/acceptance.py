"""What it means for Core to have accepted a batch, and delivering batches through a sink. Shared by every adapter.

``require_full_acceptance`` moved unchanged from the Reference REST connector (which still exposes the same name).
"""
from __future__ import annotations

import http.client
import json
import logging
from typing import Any, Iterable, Mapping

from connectors.sdk.errors import ErrorCategory

from .errors import ConnectorError

log = logging.getLogger(__name__)
MAX_REFUSAL_BYTES = 1_000_000


def only_unlinked(result: Mapping[str, Any]) -> bool:
    """True when Core refused records ONLY because their devices are not linked to an asset yet, and says it committed them
    (they are then in ``ingestion_rejections`` with their payload). Judged on ``results``: ``rejected`` is capped at 100."""
    counts, results = result.get("counts"), result.get("results")
    if result.get("transaction") != "COMMITTED" or not isinstance(counts, dict) or not isinstance(results, list):
        return False
    refused = [r for r in results if isinstance(r, dict) and r.get("outcome") == "REJECTED"]
    return (bool(refused) and len(refused) == counts.get("rejected")
            and all(r.get("reason_code") == "ASSET_UNRESOLVED" for r in refused))


def unlinked_refusal(error: Any) -> dict | None:
    """Core answers HTTP 422 when it refused every record. The body of such an ``HTTPError`` if ``only_unlinked``, else None."""
    if error.code != 422:
        return None
    try:
        result = json.loads(error.read(MAX_REFUSAL_BYTES).decode("utf-8"))
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    return result if isinstance(result, dict) and only_unlinked(result) else None


def require_full_acceptance(result: dict) -> None:
    counts = result.get("counts")
    if not isinstance(counts, dict):
        raise ConnectorError("Core ingestion response omitted record counts", category=ErrorCategory.PROTOCOL)
    rejected = counts.get("rejected")
    if isinstance(rejected, bool) or not isinstance(rejected, int) or rejected < 0:
        raise ConnectorError("Core ingestion response contains invalid rejection counts", category=ErrorCategory.PROTOCOL)
    if rejected and only_unlinked(result):
        log.warning("Core kept %d record(s) of batch %s for devices not linked to an asset yet", rejected, result.get("batch_id", "unknown"))
        return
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
