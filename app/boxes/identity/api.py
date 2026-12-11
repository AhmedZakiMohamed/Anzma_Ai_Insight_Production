"""Public contract of the Identity & Access box (docs/BLACK_BOX_ARCHITECTURE.md section 2.4). The only module other code may import.

Moved, not redesigned (step 11): Ahmed owns auth (R3-7), so the sign-in, session, role, account-token, password and mail code is
his, unchanged, and now lives in ``app/boxes/identity/impl/``. What the box adds is the shape other code calls: the per-request
scope check (``authorize_request``, formerly the user branch of the ``main.py`` middleware, R3-11), the Socket.IO session and
per-delivery checks, and the scope lookups Chat and Dashboards used to take from the DB box. ``health()`` is plain data and never
raises. Typed errors are in ``errors.py`` and re-exported here.

TRANSITIONAL SURFACE (outside ``CONTRACT_VERSION``, G-70 style): the identity routers (``auth_api``, ``admin_api``) still run
their own SQL in the handlers (doc: steps 11/20, not extracted here) and use Ahmed's modules and helpers directly, so those are
re-exported below. Removed when the handlers move into the box (Ahmed / step 22). The R3-3 names (``authorization``,
``managed_identity``, ``Principal`` of the 016 model, ``RoleGrant``, ``ROLE_DEFINITIONS``, ``is_authorized``,
``permitted_systems``, ``scope_is_subset``, ``ALL``, ``PERSONNEL_CATEGORY``) were removed in step 12 (CONTRACT_VERSION 2.0.0).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

from app.boxes.db.api import ConnectionProvider
from app.boxes.identity.errors import (AuthBackendUnavailable, AuthorizationUnavailable,  # noqa: F401  (re-exported)
                                       IdentityError)
from app.boxes.identity.impl import account_tokens, auth_service, rbac  # noqa: F401
from app.boxes.identity.impl.account_tokens import AccountTokenError  # noqa: F401
from app.boxes.identity.impl.auth_service import Principal, revoke_user_sessions  # noqa: F401
from app.boxes.identity.impl.email_service import (EmailConfigurationError, EmailDeliveryError, MailSettings,  # noqa: F401
                                                   email_service)
from app.boxes.identity.impl.passwords import PasswordPolicyError, hash_password, validate_password  # noqa: F401
from app.boxes.identity.impl.rate_limit import InMemoryTokenBucket, RateLimiter, RateLimitSettings  # noqa: F401
from app.boxes.identity.impl.rbac import Authorization, Scope  # noqa: F401
from app.boxes.identity.impl.security import (SERVICE_PRINCIPAL, cookie_secure, db_error_types, default_connection,  # noqa: F401
                                              resolve_principal, token_from_authorization)

CONTRACT_VERSION = "2.1.0"   # 2.0.0 (step 12): R3-3 public names removed (MAJOR, doc section 6); 2.1.0 (step 22c): building_id added (MINOR)


@dataclass(frozen=True)
class AccessDecision:
    """Outcome of ``authorize_request``. ``denied`` None = granted. ``hidden`` = answer 404 (the record is out of scope, so its
    existence is not disclosed) instead of 403. ``authorization`` = the loaded rbac Authorization (narrowed to the roles that
    grant this route's permission), ``rbac_systems`` = the systems the chat/analytics handler may read (None = not set)."""
    denied: str | None
    hidden: bool
    authorization: Any
    rbac_systems: list[str] | None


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

    def health(self) -> dict:
        """Plain data, never raises: {"box": "identity", "status", "contract_version", "checks"}."""


def identity_box(auth_disabled: bool, db: ConnectionProvider, config=None) -> IdentityAPI:
    """The real implementation. ``auth_disabled`` = ``Settings.auth.disabled``; ``db`` = the operational connections (health only,
    the scope SQL still goes through the DB box api, as it did in ``main.py``); ``config`` = the Config box (G-153;
    None = ``config_box()``, read at call time like the Container's)."""
    from app.boxes.identity.impl.box import IdentityImpl   # lazy: impl imports the types above
    return IdentityImpl(auth_disabled, db, CONTRACT_VERSION, config)
