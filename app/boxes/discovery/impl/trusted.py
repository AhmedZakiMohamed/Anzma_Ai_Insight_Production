"""Trusted-path checks on a snapshot a connector runtime returned, run BEFORE it is stored (docs/INGESTION_CONTRACT.md section 11.2).
The store then applies the full inventory validator. A failure carries a fixed code and never any snapshot content."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from app.boxes.discovery.errors import DiscoveryError

FUTURE_TOLERANCE = timedelta(minutes=5)


def _rejected() -> DiscoveryError:
    return DiscoveryError(422, "SNAPSHOT_REJECTED", "The snapshot failed the trusted-path checks and was not stored.")


def store_checked(store: Any, source_code: str, body: Any, *, expected_connector_id: str,
                  now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), accept_test_data: bool = False) -> Any:
    """Require scope local_server, evidence_origin live_customer_site, the expected connector_id and generated_at <= now + 5 minutes;
    then ``store.store(source_code, body)``. ``accept_test_data`` (off by default) also lets ``lab_restored_backup`` through; the
    snapshot keeps that origin, so test data is never recorded as a customer site."""
    origins = ("live_customer_site", "lab_restored_backup") if accept_test_data else ("live_customer_site",)
    if not isinstance(body, Mapping) or body.get("scope") != "local_server" or body.get("evidence_origin") not in origins \
            or body.get("connector_id") != expected_connector_id:
        raise _rejected()
    try:
        generated = datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, ValueError):
        raise _rejected() from None
    if generated.tzinfo is None or generated > now() + FUTURE_TOLERANCE:
        raise _rejected()
    return store.store(source_code, body)
