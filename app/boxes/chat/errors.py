"""Typed errors of the Chat box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.8 and 7). Moved, not redesigned: each one is a
response the old chat route raised as ``HTTPException``; ``message`` is exactly the old ``detail`` text and the edge
(``app/api/chat_lite.py``) maps each class to the old status code and body. ``code`` is stable."""


class ChatError(Exception):
    code = "CHAT_ERROR"
    retryable = False

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ChatInvalid(ChatError):
    """The message is blank after trimming (HTTP 400, detail = message)."""
    code = "CHAT_INVALID"


class ChatScopeRequired(ChatError):
    """A restricted user asked something no safely scoped tool answers (HTTP 403, detail = {code, message})."""
    code = "AUTH_SCOPE_REQUIRED"


class ChatUnavailable(ChatError):
    """The database failed while answering (HTTP 503, detail = message; no driver text)."""
    code = "CHAT_DATA_UNAVAILABLE"
    retryable = True
