"""Typed errors of the Ingestion box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.5 and 7). Moved, not redesigned:
``IngestionError`` keeps its own wire envelope (ingest 1.0, ``response()``), ``RecordRejected`` is the per-record
rejection, the identity errors are the asset-mapping errors. The legacy ``POST /events`` has its own small family."""
from typing import Any


class IngestionError(Exception):
    """A rejected ingest 1.0 request. ``status`` is the HTTP status of the wire contract; ``retry_after`` (seconds) is
    set for RATE_LIMITED and becomes the Retry-After header at the edge."""

    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False,
                 batch_id: str | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.batch_id = batch_id
        self.retry_after = retry_after

    def response(self, batch_id: str | None = None) -> dict[str, Any]:
        value = {"error": {"code": self.code, "message": self.message, "retryable": self.retryable}}
        if batch_id:
            value["batch_id"] = batch_id
        return value


class RecordRejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class IdentityNotFound(ValueError):
    """A requested building, source, or in-scope asset does not exist."""


class IdentityConflict(ValueError):
    """An external ID already has a different canonical mapping."""


class InvalidExternalId(ValueError):
    """An external ID is empty or outside the existing database length constraint."""


class EventError(Exception):
    """Legacy ``POST /events`` outcomes. ``message`` is safe to show; the edge keeps the old ``{"detail": message}``."""
    code = "EVENT_ERROR"
    retryable = False

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class EventInvalid(EventError):
    """Unknown asset, unknown event type, or a type not allowed for the asset's system (HTTP 422)."""
    code = "EVENT_INVALID"


class EventConflict(EventError):
    """The same asset, event type and timestamp already exists (HTTP 409)."""
    code = "EVENT_CONFLICT"


class EventUnavailable(EventError):
    """The database cannot be reached (HTTP 503)."""
    code = "EVENT_UNAVAILABLE"
    retryable = True
