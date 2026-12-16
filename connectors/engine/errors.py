"""The connector failure type shared by the engine and the adapters that use it."""
from __future__ import annotations

from connectors.sdk.errors import ErrorCategory


class ConnectorError(RuntimeError):
    """A connector/engine failure with a fixed, credential-free message.

    ``category`` is the optional SDK classification (``None`` = not classified, never guessed). Adding it changes neither the type
    nor the message of any existing failure.
    """

    def __init__(self, message: str = "", *, category: ErrorCategory | None = None):
        super().__init__(message)
        self.category = category
