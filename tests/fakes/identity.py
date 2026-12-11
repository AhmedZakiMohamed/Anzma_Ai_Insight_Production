"""Fake Identity box (IdentityAPI) for tests of routers, the middleware, the shell and other boxes: no database.

Scripted: ``principals`` maps a token to a Principal (anything else = no principal), ``decisions`` maps a path to the
AccessDecision ``authorize_request`` returns (default = granted with ``authorization``), ``codes`` is what ``building_codes``
answers, ``ids`` maps a building code to its id (unknown = None). It keeps the real rule that a service principal is not a user (``authenticate_socket`` refuses it) and its plain-data
health. Every call is recorded in ``calls``."""
from __future__ import annotations

from app.boxes.identity.api import AccessDecision, AuthBackendUnavailable, AuthorizationUnavailable, Principal

CONTRACT_VERSION = "2.1.0"


class FakeIdentity:
    def __init__(self, *, principals: dict | None = None, decisions: dict | None = None, authorization=None, codes=(), ids: dict | None = None,
                 auth_disabled: bool = False, backend_down: bool = False, authz_down: bool = False, down: bool = False,
                 service_routes=(("POST", "/events"), ("POST", "/alerts/run"))):
        self.principals, self.decisions, self.authorization = dict(principals or {}), dict(decisions or {}), authorization
        self.codes, self.ids, self.auth_disabled = list(codes), dict(ids or {}), auth_disabled
        self.backend_down, self.authz_down, self.down = backend_down, authz_down, down
        self.service_routes, self.calls = set(service_routes), []

    def resolve_principal(self, token):
        self.calls.append(("resolve_principal", token))
        if self.backend_down:
            raise AuthBackendUnavailable("database unavailable")
        return self.principals.get(token)

    def token_from_authorization(self, value):
        scheme, sep, token = (value or "").partition(" ")
        return token.strip() or None if sep and scheme.lower() == "bearer" else None

    def service_route_allowed(self, method, path):
        return (method.upper(), path) in self.service_routes

    def validate_security(self):
        self.calls.append(("validate_security",))

    def require_service_token(self):
        self.calls.append(("require_service_token",))

    async def authorize_request(self, principal, *, method, path, query_params, client_ip, read_json):
        self.calls.append(("authorize_request", principal, method, path))
        if self.authz_down:
            raise AuthorizationUnavailable()
        return self.decisions.get(path, AccessDecision(None, False, self.authorization, None))

    def alert_delivery_decision(self, principal, building_id, system_code):
        self.calls.append(("alert_delivery_decision", building_id, system_code))
        if self.auth_disabled or principal is None:
            return "allow"
        return "revoke" if principal.kind == "service" else "allow"

    async def authenticate_socket(self, auth, cookie_header):
        token = auth.get("token") if isinstance(auth, dict) else None
        principal = self.resolve_principal(token) if not self.backend_down else None
        return principal if principal is not None and principal.kind == "user" else None

    def load_socket_authorization(self, principal):
        return self.authorization if principal is not None and principal.kind == "user" else None

    def building_codes(self, building_ids):
        self.calls.append(("building_codes", tuple(building_ids)))
        return list(self.codes)

    def building_id(self, building_code):
        self.calls.append(("building_id", building_code))
        return self.ids.get(building_code)

    def restrict_filter_options(self, result, authorization, asset_pairs):
        return result

    def health(self) -> dict:
        return {"box": "identity", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tables", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
