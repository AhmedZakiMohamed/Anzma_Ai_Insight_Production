"""Typed errors of the Dashboards box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.9 and 7). Moved, not redesigned: each one is a
response the dashboard routes already gave; ``message`` is exactly the old ``detail`` text and the edges (``app/api/frontend_api.py``,
``app/main.py``) map each class to the old status code. ``code`` is stable. No driver text is ever carried."""


class DashboardsError(Exception):
    code = "DASHBOARD_ERROR"
    retryable = False

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class DashboardsInvalid(DashboardsError, ValueError):
    """Bad input (hours out of range, unknown building, bad time): HTTP 400, detail = message. A ValueError, as the old one was."""
    code = "DASHBOARD_INVALID"


class DashboardsBuildingNotFound(DashboardsInvalid):
    """The requested building code is not registered (HTTP 400)."""
    code = "DASHBOARD_BUILDING_NOT_FOUND"


class DashboardsNoData(DashboardsInvalid):
    """The database has no data to show. Overview / trends / filters / equipment health answer 503, /dashboard/summary 400
    (the old NoDataError was a DashboardError, a ValueError, and that route caught the parent first)."""
    code = "DASHBOARD_NO_DATA"
    retryable = True


class DashboardsAuthorizationError(DashboardsError, PermissionError):
    """The caller's data scope does not allow the request (HTTP 403, detail = {code, message}); ``code`` is per case."""
    retryable = False

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class DashboardsUnavailable(DashboardsError):
    """The database failed while reading (HTTP 503, detail = message; never driver text)."""
    code = "DASHBOARD_DATA_UNAVAILABLE"
    retryable = True

    def __init__(self, message: str = "Database unavailable"):
        super().__init__(message)
