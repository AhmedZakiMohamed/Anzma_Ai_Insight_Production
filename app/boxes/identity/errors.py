"""Typed errors of the Identity box (docs/BLACK_BOX_ARCHITECTURE.md sections 2.4 and 7). Moved, not redesigned: each one is a
response the middleware or the auth routes already gave; ``message`` is the old fixed text. No driver text is ever carried.
Errors that already existed in Ahmed's modules (``AccountTokenError``, ``PasswordPolicyError``, ``EmailConfigurationError``,
``EmailDeliveryError``) stay where they are and are re-exported by ``api.py``."""


class IdentityError(RuntimeError):
    code = "IDENTITY_ERROR"
    retryable = False

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = message


class AuthBackendUnavailable(IdentityError):
    """The credential store (the database) cannot be reached. Callers answer 503, never 401."""
    code = "AUTH_UNAVAILABLE"
    retryable = True


class AuthorizationUnavailable(IdentityError):
    """The scope lookup or the audit insert failed: HTTP 503 AUTHZ_UNAVAILABLE (the request is neither granted nor denied)."""
    code = "AUTHZ_UNAVAILABLE"
    retryable = True

    def __init__(self, message: str = "Authorization could not be verified. Try again shortly."):
        super().__init__(message)
