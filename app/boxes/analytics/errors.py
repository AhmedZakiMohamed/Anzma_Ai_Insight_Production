"""Typed errors of the Analytics box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.6 and 7). Moved, not redesigned: the
classes keep their old bases (``PermissionError``, ``ValueError``, ``RuntimeError``) because callers catch those, and the
edge keeps its existing HTTP mapping per route. ``code`` is stable, ``retryable`` says whether the same call may succeed
later; the message is safe to show."""


class AnalyticsAuthorizationError(PermissionError):
    retryable = False

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class AnalyticsBuildingNotFound(ValueError):
    """The requested building code is not registered."""
    code = "ANALYTICS_BUILDING_NOT_FOUND"
    retryable = False


class AnalyticsDataUnavailable(RuntimeError):
    """The data needed for an analytics operation is unavailable."""
    code = "ANALYTICS_DATA_UNAVAILABLE"
    retryable = True


class DeviceError(Exception):
    """A refused Device problems request; ``status`` is the HTTP answer."""
    retryable = False

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ToolRegistryError(Exception):
    """A tool registry misuse (unknown or duplicate tool, incomplete default set): a caller bug, not model input."""
    code = "TOOL_REGISTRY_ERROR"
    retryable = False
