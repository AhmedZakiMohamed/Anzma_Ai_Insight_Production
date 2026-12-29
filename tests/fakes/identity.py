"""Fake Identity box (IdentityAPI) for tests of routers, the middleware, the shell and other boxes: no database.

Scripted: ``principals`` maps a token to a Principal (anything else = no principal), ``decisions`` maps a path to the
AccessDecision ``authorize_request`` returns (default = granted with ``authorization``), ``codes`` is what ``building_codes``
answers, ``ids`` maps a building code to its id (unknown = None). It keeps the real rule that a service principal is not a user (``authenticate_socket`` refuses it) and its plain-data
health. The account and administration methods (step 22d) return ``results[name]`` (a plain dict / None / bool by default) or raise
``refusals[name]`` (an ``IdentityRefusal``). Every call is recorded in ``calls``."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.boxes.identity.api import (AccessDecision, AuthBackendUnavailable, AuthorizationUnavailable, LoginOutcome, Principal)

CONTRACT_VERSION = "3.3.0"

# Defaults of the admin methods: the smallest valid shape of what the real box returns (the routers type their responses).
_ROLE = {"role_id": 1, "name": "Role", "description": None, "is_system": False, "created_at": None, "permission_codes": [], "scopes": []}
_ROLE_CREATED = {"role_id": 1, "name": "Role", "description": None, "is_system": False, "permission_codes": [], "scopes": []}
_ACCESS = {"role_ids": [], "personal": {"permission_codes": [], "scopes": []}, "effective": {"permissions": [], "scopes": []}}
_USER = {"user_id": 1, "email": "user@example.test", "display_name": None, "status": "active", "expires_at": None, "created_at": None,
         "last_login_at": None, "roles": [], "can_disable": True, "can_delete": False, "disabled_at": None}
_REMOVED = {"sessions": 0, "tokens": 0, "layouts": 0, "role_assignments": 0, "personal_access": {"roles": 0, "permissions": 0, "scopes": 0}}


class FakeIdentity:
    def __init__(self, *, principals: dict | None = None, decisions: dict | None = None, authorization=None, codes=(), ids: dict | None = None,
                 auth_disabled: bool = False, backend_down: bool = False, authz_down: bool = False, down: bool = False,
                 service_routes=(("POST", "/events"), ("POST", "/alerts/run")), results: dict | None = None,
                 refusals: dict | None = None):
        self.principals, self.decisions, self.authorization = dict(principals or {}), dict(decisions or {}), authorization
        self.results, self.refusals = dict(results or {}), dict(refusals or {})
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

    # ---- account flows and administration (step 22d) ----
    def _call(self, name, default=None, /, **args):   # positional-only: admin_create_role passes a keyword called name
        self.calls.append((name, args))
        if name in self.refusals:
            raise self.refusals[name]
        return self.results.get(name, default)

    def login_retry_after(self, client_ip):
        return self._call("login_retry_after", None, client_ip=client_ip)

    def login(self, *, email, password, source_ip, user_agent):
        ok = LoginOutcome(True, "OK", None, "T" * 43, Principal("user", 1, "u@example.test", "U", 5),
                          datetime.now(timezone.utc) + timedelta(hours=8))
        return self._call("login", ok, email=email, source_ip=source_ip, user_agent=user_agent)

    def change_password(self, principal, *, current_password, new_password, source_ip):
        self._call("change_password", None, principal=principal, source_ip=source_ip)

    def cookie_secure(self):
        return self._call("cookie_secure", False)

    def session_max_age(self):
        return self._call("session_max_age", 8 * 60 * 60)

    def revoke_session(self, token, source_ip=None):
        return self._call("revoke_session", True, token=token, source_ip=source_ip)

    def account_link_retry_after(self, client_ip):
        return self._call("account_link_retry_after", None, client_ip=client_ip)

    def accept_account_token(self, *, token, password, purpose, source_ip):
        self._call("accept_account_token", None, purpose=purpose, source_ip=source_ip)

    def request_password_reset(self, email, source_ip):
        return self._call("request_password_reset", None, email=email, source_ip=source_ip)

    def send_password_reset_email(self, mail):
        self._call("send_password_reset_email", None, mail=mail)

    def admin_create_invitation(self, principal, authorization, *, email, display_name, roles, expires_at, source_ip):
        return self._call("admin_create_invitation", {"user_id": 1, "status": "pending", "invite_url": "http://fake/accept-invite", "expires_at": "2030-01-01T00:00:00+00:00", "email_status": "sent"}, email=email, roles=roles)

    def admin_issue_account_link(self, principal, authorization, user_id, *, purpose, source_ip):
        return self._call("admin_issue_account_link", {"user_id": user_id, "status": "active", "url": "http://fake/link", "expires_at": "2030-01-01T00:00:00+00:00", "email_status": "sent"}, user_id=user_id, purpose=purpose)

    def admin_revoke_invitation(self, principal, authorization, user_id, source_ip):
        return self._call("admin_revoke_invitation", {"status": "revoked"}, user_id=user_id)

    def admin_list_permissions(self):
        return self._call("admin_list_permissions", {"items": [], "count": 0, "groups": []})

    def admin_list_roles(self):
        return self._call("admin_list_roles", {"items": [], "count": 0, "permission_catalogue": []})

    def admin_create_role(self, principal, name, description, source_ip):
        return self._call("admin_create_role", {**_ROLE_CREATED, "name": name}, name=name)

    def admin_update_role(self, principal, authorization, role_id, changes, scopes, source_ip):
        return self._call("admin_update_role", {**_ROLE, "role_id": role_id}, role_id=role_id, changes=changes, scopes=scopes)

    def admin_delete_role(self, principal, role_id, source_ip):
        return self._call("admin_delete_role", {"status": "deleted", "role_id": role_id}, role_id=role_id)

    def admin_scope_options(self, authorization):
        return self._call("admin_scope_options", {"buildings": [], "system_types": []})

    def admin_get_user_access(self, user_id):
        return self._call("admin_get_user_access", _ACCESS, user_id=user_id)

    def admin_put_user_access(self, principal, authorization, user_id, role_ids, permission_codes, scopes, source_ip):
        return self._call("admin_put_user_access", _ACCESS, user_id=user_id, role_ids=role_ids, permission_codes=permission_codes,
                          scopes=scopes)

    def admin_list_users(self, principal, q, status, limit, offset):
        return self._call("admin_list_users", {"items": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}, q=q, status=status, limit=limit, offset=offset)

    def admin_get_user(self, principal, user_id):
        return self._call("admin_get_user", {**_USER, "user_id": user_id}, user_id=user_id)

    def admin_update_user(self, principal, authorization, user_id, changes, source_ip):
        return self._call("admin_update_user", {**_USER, "user_id": user_id}, user_id=user_id, changes=changes)

    def admin_delete_user(self, principal, authorization, user_id, confirm_email, source_ip):
        return self._call("admin_delete_user", {"status": "deleted", "user_id": user_id, "removed": _REMOVED}, user_id=user_id, confirm_email=confirm_email)

    def admin_list_audit(self, action, actor_user_id, target_type, target_id, occurred_after, occurred_before, limit, offset,
                         exclude_actions=None):
        return self._call("admin_list_audit", {"items": [], "total": 0, "limit": limit, "offset": offset, "next_offset": None}, action=action, limit=limit, offset=offset,
                          exclude_actions=list(exclude_actions) if exclude_actions else None)

    def health(self) -> dict:
        return {"box": "identity", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tables", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
