"""Typed errors of the DB box (docs/BLACK_BOX_ARCHITECTURE.md section 7). Messages never carry driver text:
drivers echo hosts, users and sometimes passwords, so only the exception type name is logged (G-17)."""


class DbError(Exception):
    code = "DB_ERROR"
    retryable = False

    def __init__(self, message: str = "database error"):
        super().__init__(message)
        self.message = message


class DbUnavailable(DbError, RuntimeError):
    """The database cannot be reached or the connection was lost. Edges map it to HTTP 503. RuntimeError too, as
    the old ``db_adapter.DatabaseUnavailable`` (an alias of this class) always was."""
    code = "DB_UNAVAILABLE"
    retryable = True

    def __init__(self, message: str = "database unavailable"):
        super().__init__(message)
