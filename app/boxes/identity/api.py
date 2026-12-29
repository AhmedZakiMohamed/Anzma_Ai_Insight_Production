"""Public contract of the Identity & Access box (docs/BLACK_BOX_ARCHITECTURE.md section 2.4). The only module other code may import.

Moved, not redesigned (step 11): Ahmed owns auth (R3-7), so the sign-in, session, role, account-token, password and mail code is
his, unchanged, and now lives in ``app/boxes/identity/impl/``. What the box adds is the shape other code calls: the per-request
scope check (``authorize_request``, formerly the user branch of the ``main.py`` middleware, R3-11), the Socket.IO session and
per-delivery checks, and the scope lookups Chat and Dashboards used to take from the DB box. ``health()`` is plain data and never
raises. Typed errors are in ``errors.py`` and re-exported here.

Step 22d: the sign-in, account-link and administration handlers of ``auth_api`` / ``admin_api`` moved into the box (the ``admin_*``,
``login*``, ``account_link*`` ... methods below, implemented in ``impl/account_flows.py`` and ``impl/admin.py``); the routers are thin
and Container-injected (``create_router(identity)``), and a refused request is the typed ``IdentityRefusal`` that the edge maps to
the same JSON. The re-exports only those routers needed (``auth_service``, ``account_tokens``, ``email_service``,
``default_connection``, ``db_error_types``, ``cookie_secure``, ``resolve_principal``, the mail and rate-limit types) are gone
(CONTRACT_VERSION 3.0.0). Still re-exported, outside ``CONTRACT_VERSION`` (G-70 style): ``rbac``, ``Authorization``, ``Scope``
(other routers and ``use_case.py`` read them), ``Principal``, ``SERVICE_PRINCIPAL``, ``token_from_authorization``,
``InMemoryTokenBucket`` (the Container), and ``hash_password`` / ``validate_password`` / ``PasswordPolicyError`` /
``revoke_user_sessions`` (the operator scripts). The R3-3 names were removed in step 12 (CONTRACT_VERSION 2.0.0).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Protocol

from app.boxes.db.api import ConnectionProvider
from app.boxes.identity.errors import (AuthBackendUnavailable, AuthorizationUnavailable,  # noqa: F401  (re-exported)
                                       IdentityError, IdentityRefusal)
from app.boxes.identity.impl import rbac  # noqa: F401
from app.boxes.identity.impl.auth_service import LoginOutcome, Principal, revoke_user_sessions  # noqa: F401
from app.boxes.identity.impl.passwords import PasswordPolicyError, hash_password, validate_password  # noqa: F401
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket  # noqa: F401
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: F401
from app.boxes.identity.impl.security import SERVICE_PRINCIPAL, token_from_authorization  # noqa: F401

CONTRACT_VERSION = "3.3.0"   # 3.3.0 (2026-12-13): change_password added for POST /auth/change-password (MINOR). 3.2.0 (2026-12-13): Scope gained the optional display-only building_code, outside equality/hash/ordering, returned by GET /auth/me (MINOR). 3.1.0 (2026-12-13): admin_list_audit gained the optional exclude_actions (MINOR). 3.0.0 (step 22d): the identity routers' handlers moved into the box, 25 methods added, IdentityRefusal added, the transitional re-exports they needed removed (MAJOR). 2.1.0 (step 22c): building_id added (MINOR). 2.0.0 (step 12): R3-3 public names removed (MAJOR, doc section 6)


# ---- one role on the caller's own cursor (ticket teams; outside CONTRACT_VERSION, G-70 style). ``actor`` is the signed-in user's
# Authorization. The same guard as the user screens applies (users.manage, no escalation); a refusal is IdentityRefusal. No commit. ----
def grant_role(cur: Any, actor: Authorization, user_id: int, role_id: int, *, team_id: int | None = None,
               source_ip: str | None = None) -> bool:
    """True when this call gave the role, False when the user already had it."""
    from app.boxes.identity.impl import admin   # lazy: impl imports the types here
    return admin.grant_role(cur, actor, user_id, role_id, team_id=team_id, source_ip=source_ip)


def revoke_role(cur: Any, actor: Authorization, user_id: int, role_id: int, *, team_id: int | None = None,
                source_ip: str | None = None) -> None:
    from app.boxes.identity.impl import admin
    admin.revoke_role(cur, actor, user_id, role_id, team_id=team_id, source_ip=source_ip)


def require_assignable_role(cur: Any, actor: Authorization, role_id: int) -> None:
    """Refuse (IdentityRefusal) a role the actor may not assign, before anyone receives it."""
    from app.boxes.identity.impl import admin
    admin.require_assignable_role(cur, actor, role_id)


def lock_administrators(cur: Any) -> None:
    """The last-administrator lock; take it before any account row lock in a transaction that may revoke a role."""
    from app.boxes.identity.impl import admin
    admin.lock_administrators(cur)


def record_audit(cur: Any, actor: Authorization, *, action: str, target_type: str, target_id: int | str, detail: dict,
                 source_ip: str | None) -> None:
    """One ``audit_log`` row on the caller's cursor."""
    from app.boxes.identity.impl import admin
    admin.record_audit(cur, actor, action=action, target_type=target_type, target_id=target_id, detail=detail,
                       source_ip=source_ip)


def role_access(cur: Any, role_id: int) -> Authorization | None:
    """The permissions and scopes of one role; None for an unknown or a personal role."""
    from app.boxes.identity.impl import admin
    return admin.role_access(cur, role_id)


def scope_choices(cur: Any, actor: Authorization) -> dict:
    """{"buildings": [{building_id, building_code, name}], "system_types": [{code}]} inside the actor's scopes. The caller
    checks the permission."""
    from app.boxes.identity.impl import admin
    return admin.scope_choices(cur, actor)


def role_names(cur: Any) -> list[dict]:
    """{"role_id", "name"} of the assignable (not personal) roles, and nothing else about them. The caller checks the permission."""
    from app.boxes.identity.impl import admin
    return admin.role_names(cur)


# ---- plain mail (ticket emails; outside CONTRACT_VERSION like the role functions above) ----
def mail_settings() -> Any:
    """The validated mail settings; raises the Config box's MailConfigurationError when they are missing or wrong."""
    from app.boxes.identity.impl.email_service import email_service
    return email_service.settings()


def send_plain_email(recipient: str, subject: str, text: str, *, settings: Any) -> None:
    """Send one text email now. Raises on a refused address or a failed delivery."""
    from app.boxes.identity.impl.email_service import email_service
    email_service.send_plain(recipient, subject, text, settings=settings)


@dataclass(frozen=True)
class AccessDecision:
    """Outcome of ``authorize_request``. ``denied`` None = granted. ``hidden`` = answer 404 (the record is out of scope, so its
    existence is not disclosed) instead of 403. ``authorization`` = the loaded rbac Authorization (narrowed to the roles that
    grant this route's permission), ``rbac_systems`` = the systems the chat/analytics handler may read (None = not set)."""
    denied: str | None
    hidden: bool
    authorization: Any
    rbac_systems: list[str] | None


@dataclass(frozen=True)
class PasswordResetMail:
    """The self-service reset mail ``request_password_reset`` issued a link for; hand it to ``send_password_reset_email`` (background)."""
    recipient: str = field(repr=False)  # repr=False: the raw token and the address must never reach a log by accident
    display_name: str = field(repr=False)
    raw_token: str = field(repr=False)
    expires_at: datetime
    settings: Any = field(repr=False)


class IdentityAPI(Protocol):
    auth_disabled: bool
    """True only for an explicit local demo (ANZMA_AUTH_DISABLED, Config validates it): every check below then allows."""

    def resolve_principal(self, token: str | None) -> Principal | None:
        """Who is behind this credential (cookie session, bearer session token or the legacy service token), or None.
        Raises AuthBackendUnavailable when the credential store cannot be reached (callers answer 503, never 401)."""

    def token_from_authorization(self, value: str | None) -> str | None:
        """The bearer token of an ``Authorization`` header value, or None."""

    def service_route_allowed(self, method: str, path: str) -> bool:
        """Whether the legacy shared service credential may call this route (POST /events and POST /alerts/run only)."""

    def validate_security(self) -> None:
        """Startup check of the security settings (auth off only in a local demo, production needs secure cookies). Raises."""

    def require_service_token(self) -> None:
        """Startup check: the legacy shared service token, while enabled, must be at least 32 characters. Raises RuntimeError."""

    async def authorize_request(self, principal: Principal, *, method: str, path: str, query_params: Any,
                                client_ip: str | None, read_json: Callable[[], Awaitable[Any]]) -> AccessDecision:
        """The route-permission and data-scope decision for a signed-in user, with the ``audit_log`` row (granted or denied).
        ``read_json`` returns the parsed request body (only called for the routes whose scope is in the body). Raises
        AuthorizationUnavailable when the lookup or the audit insert fails; the request is then neither granted nor denied."""

    def alert_delivery_decision(self, principal: Principal | None, building_id: int, system_code: str) -> str:
        """Per live-alert delivery: ``allow``, ``scope`` (skip this socket), ``revoke`` (session gone) or ``unavailable``."""

    async def authenticate_socket(self, auth: dict | None, cookie_header: str | None) -> Principal | None:
        """The signed-in user behind a Socket.IO connection, or None (refuse the connection)."""

    def load_socket_authorization(self, principal: Principal | None) -> Any:
        """The user's current ``alerts.view`` Authorization if the session is still live, else None."""

    def building_codes(self, building_ids: Any) -> list[str]:
        """Building codes for the caller's authorized building ids (the scope lookup Chat took from the DB box)."""

    def building_id(self, building_code: str) -> int | None:
        """The building id of a building code, or None when the code is unknown (the scope lookup Dashboards and the connector
        test check took from the DB box). Database errors propagate as before."""

    def restrict_filter_options(self, result: dict, authorization: Any, asset_pairs: Any) -> dict:
        """The dashboard filter options narrowed to the caller's scope."""

    # ---- account flows (step 22d; was SQL in the auth_api handlers). A refused request raises IdentityRefusal(status, code, message,
    # retry_after); an unreachable database is IdentityRefusal 503 with the flow's own text. ``source_ip`` is the client address or None. ----
    def login_retry_after(self, client_ip: str | None) -> int | None:
        """Consume one sign-in attempt of this address (per process): None = allowed, else seconds to wait (429 AUTH_RATE_LIMITED)."""

    def login(self, *, email: Any, password: Any, source_ip: str | None, user_agent: str | None) -> LoginOutcome:
        """Check the credentials on one connection (the failure counter, lock and audit row are committed too). Returns the successful
        outcome (principal, session token, expires_at); raises IdentityRefusal for a failed sign-in (401/403/429) or 503."""

    def change_password(self, principal: Principal, *, current_password: Any, new_password: Any, source_ip: str | None) -> None:
        """Change the signed-in user's own password: verify ``current_password`` (a wrong one feeds the same failure counter and lock as
        ``login``), check the new one against the shared policy and that it differs, store the hash, revoke every other session of the
        user (``principal.session_id`` stays), audit ``auth.password_changed``. Returns None; raises IdentityRefusal: 403
        AUTH_CURRENT_PASSWORD_INCORRECT, 429 AUTH_ACCOUNT_LOCKED (Retry-After), 422 AUTH_PASSWORD_POLICY, 403 AUTH_PASSWORD_NOT_LOCAL, 503."""

    def cookie_secure(self) -> bool:
        """Whether session cookies carry the Secure flag (the Config box's ``auth.cookie_secure``, read at call time)."""

    def session_max_age(self) -> int:
        """Lifetime in seconds of a session cookie created from a bearer session (``session_hours`` * 3600)."""

    def revoke_session(self, token: str | None, source_ip: str | None = None) -> bool:
        """Best-effort sign-out of a cookie session; never raises (False = nothing revoked or the database is down)."""

    def account_link_retry_after(self, client_ip: str | None) -> int | None:
        """Consume one account-link attempt (accept invite, reset password, forgot password) of this address; None = allowed."""

    def accept_account_token(self, *, token: Any, password: Any, purpose: str, source_ip: str | None) -> None:
        """Complete an invitation (``purpose`` invite) or a password reset (``password_reset``). Raises IdentityRefusal (400/4xx/503)."""

    def request_password_reset(self, email: Any, source_ip: str | None) -> PasswordResetMail | None:
        """Self-service reset request: checks the mail settings first (IdentityRefusal 503 when missing), then, for an eligible local
        account, issues the link and audits it. None = nothing to send (the edge answers 202 either way)."""

    def send_password_reset_email(self, mail: PasswordResetMail) -> None:
        """Send the reset mail (run in the background); a delivery failure is logged without address, token or URL and never raised."""

    def admin_create_invitation(self, principal: Principal, authorization: Any, *, email: str, display_name: str, roles: list[str],
                                expires_at: datetime | None, source_ip: str | None) -> dict:
        """Create a pending user with roles and an invitation, then mail it. Role and scope escalation are refused (403)."""

    def admin_issue_account_link(self, principal: Principal, authorization: Any, user_id: int, *, purpose: str,
                                 source_ip: str | None) -> dict:
        """Re-issue an invitation (``invite``) or issue a password-reset link (``password_reset``) for a user, and mail it."""

    def admin_revoke_invitation(self, principal: Principal, authorization: Any, user_id: int, source_ip: str | None) -> dict:
        """Revoke the open invitation of a user (404 ACCOUNT_INVITE_NOT_FOUND when there is none). The audit row is written either way."""

    # ---- administration (step 22d; was SQL in the admin_api handlers). The edge checks the caller's permission and passes the
    # caller's principal / authorization; role scopes are dicts {"building_code", "system_type_code"}. ----
    def admin_list_permissions(self) -> dict:
        """The fixed permission catalogue, flat and grouped."""

    def admin_list_roles(self) -> dict:
        """The non-personal roles with their permissions and scopes, and the permission catalogue."""

    def admin_create_role(self, principal: Principal, name: str, description: str | None, source_ip: str | None) -> dict:
        """Create a role (audited, committed)."""

    def admin_update_role(self, principal: Principal, authorization: Any, role_id: int, changes: dict, scopes: list[dict],
                          source_ip: str | None) -> dict:
        """Change name, description, permissions or scopes of a role; ``changes`` = the fields the client sent, ``scopes`` = the scope list."""

    def admin_delete_role(self, principal: Principal, role_id: int, source_ip: str | None) -> dict:
        """Delete an unused, non-system, non-personal role."""

    def admin_scope_options(self, authorization: Any) -> dict:
        """The buildings and system types the caller's own scopes allow them to hand out."""

    def admin_get_user_access(self, user_id: int) -> dict:
        """A user's role ids, personal access and effective access."""

    def admin_put_user_access(self, principal: Principal, authorization: Any, user_id: int, role_ids: list[int],
                              permission_codes: list[str], scopes: list[dict], source_ip: str | None) -> dict:
        """Replace a user's roles and personal access (audited when it changed)."""

    def admin_list_users(self, principal: Principal, q: str | None, status: str | None, limit: int, offset: int) -> dict:
        """One page of users with their roles."""

    def admin_get_user(self, principal: Principal, user_id: int) -> dict:
        """One user (404 USER_NOT_FOUND)."""

    def admin_update_user(self, principal: Principal, authorization: Any, user_id: int, changes: dict, source_ip: str | None) -> dict:
        """Change a user's email, name, status, expiry or roles; disabling also revokes sessions and open links."""

    def admin_delete_user(self, principal: Principal, authorization: Any, user_id: int, confirm_email: Any, source_ip: str | None) -> dict:
        """Permanently delete a disabled or pending user after the exact email is confirmed."""

    def admin_list_audit(self, action: str | None, actor_user_id: int | None, target_type: str | None, target_id: str | None,
                         occurred_after: datetime | None, occurred_before: datetime | None, limit: int, offset: int,
                         exclude_actions: Sequence[str] | None = None) -> dict:
        """One page of the audit log (422 AUDIT_FILTER_INVALID when the dates are reversed). ``exclude_actions`` hides rows whose
        action is any listed value (total and paging count the same rows); None or empty = no exclusion; the same value in
        ``action`` and ``exclude_actions`` gives an empty page."""

    def health(self) -> dict:
        """Plain data, never raises: {"box": "identity", "status", "contract_version", "checks"}."""


def identity_box(auth_disabled: bool, db: ConnectionProvider, config=None, *, login_limiter=None, account_link_limiter=None,
                 connect=None, mailer=None) -> IdentityAPI:
    """The real implementation. ``auth_disabled`` = ``Settings.auth.disabled``; ``db`` = the operational connections (health only,
    the scope SQL still goes through the DB box api, as it did in ``main.py``); ``config`` = the Config box (G-153;
    None = ``config_box()``, read at call time like the Container's). Optional, behaviour-preserving defaults (MINOR): the two
    per-address limiters (``login_limiter``, ``account_link_limiter``; None = a token bucket from ``config`` login / account-link
    rate limits, one per box), ``connect`` (opens the account / administration connection; None = the DB box's ``connect``) and
    ``mailer`` (None = the process mail service)."""
    from app.boxes.identity.impl.box import IdentityImpl   # lazy: impl imports the types above
    return IdentityImpl(auth_disabled, db, CONTRACT_VERSION, config, login_limiter=login_limiter,
                        account_link_limiter=account_link_limiter, connect=connect, mailer=mailer)
