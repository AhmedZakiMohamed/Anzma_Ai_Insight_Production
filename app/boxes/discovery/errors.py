"""Typed errors of the Discovery box. ``status`` is the HTTP status a future edge would use; ``message`` is safe to show
(it never contains a node id, name or path)."""


class DiscoveryError(Exception):
    def __init__(self, status: int, code: str, message: str, reason: str | None = None):
        super().__init__(message)
        self.reason = reason   # 502 DISCOVERY_FAILED only: the fixed gateway code
        self.status = status
        self.code = code
        self.message = message


# Gateway codes -> True when Core should retry. AUTH_FAILED is a stop: on the shared loopback a wrong token locks the operator out (limiter). Fixed tokens; a gateway error never carries runtime, vendor or path text.
GATEWAY_CODES = {"NOT_CONFIGURED": False, "DISABLED": False, "NOT_FOUND": False, "UNSUPPORTED": False, "TOO_LARGE": False,
                 "SOURCE_AUTH_FAILED": False, "AUTH_FAILED": False, "RATE_LIMITED": True, "UNREACHABLE": True,
                 "TLS_FAILED": True, "BAD_RESPONSE": True, "TIMEOUT": True, "SOURCE_ERROR": True}   # last two: retried 3 times, then stop (O7)


class GatewayError(Exception):
    def __init__(self, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry = GATEWAY_CODES[code]
        self.retry_after = retry_after   # seconds, 429 only, capped at 900
