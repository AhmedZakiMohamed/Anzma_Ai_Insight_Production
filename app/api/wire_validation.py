"""Request validation shared by ``POST /alerts`` (alerts_api) and ``POST /events`` (ingestion_api); one owner, both routers
import it. Moved verbatim from alerts_api (G-84): same rules, same error texts."""
from datetime import datetime, timedelta, timezone

SEVERITIES = ("INFO", "WARNING", "CRITICAL")
FUTURE_TOLERANCE = timedelta(minutes=5)          # same rule as API_CONTRACT.md: now + 5 min at most


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone, e.g. 2026-11-11T08:00:00Z")
    return value.astimezone(timezone.utc)


def normalize_severity(v: str) -> str:
    v = v.upper()
    if v not in SEVERITIES:
        raise ValueError("severity must be INFO, WARNING or CRITICAL")
    return v
