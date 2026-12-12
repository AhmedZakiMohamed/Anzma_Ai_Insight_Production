"""Typed errors of the Alerts & Incidents box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.7 and 7). Moved, not redesigned:
the old handlers raised ``LookupError`` / ``ValueError`` (and ``HTTPException`` with fixed texts); each class keeps that
builtin as a base so ``except LookupError`` / ``except ValueError`` at the edge still catches it. ``message`` is safe to
show and is exactly the text the old route put in ``detail``. ``incident_engine.set_status`` raises plain ``LookupError``
(unknown incident) and ``ValueError`` (illegal move) and is passed through unchanged: 404 / 409 at the edge."""


class AlertsError(Exception):
    code = "ALERTS_ERROR"
    retryable = False

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class AlertNotFound(AlertsError, LookupError):
    code = "ALERT_NOT_FOUND"


class IncidentNotFound(AlertsError, LookupError):
    code = "INCIDENT_NOT_FOUND"


class UnknownBuilding(AlertsError, ValueError):
    code = "UNKNOWN_BUILDING"


class UnknownRule(AlertsError, ValueError):
    code = "UNKNOWN_RULE"


class UnknownAsset(AlertsError, ValueError):
    code = "UNKNOWN_ASSET"


class DuplicateAlert(AlertsError, ValueError):
    code = "DUPLICATE_ALERT"
