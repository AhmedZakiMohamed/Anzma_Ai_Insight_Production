"""Typed errors of the Discovery box. ``status`` is the HTTP status a future edge would use; ``message`` is safe to show
(it never contains a node id, name or path)."""


class DiscoveryError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
