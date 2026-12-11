"""The Identity box implementation (private). Moved, not redesigned (step 11): the per-request scope check that was the
``authenticate_user_api`` middleware in ``main.py`` (scope SQL and the ``audit_log`` insert unchanged), the Socket.IO session and
per-delivery checks, and the building lookups other boxes used to take from the DB box. Authentication, RBAC loading, account
tokens, passwords and mail stay in Ahmed's modules next to this file. Logger ``anzma.identity``; no driver text leaves."""
from __future__ import annotations

import asyncio
import json
import logging
from time import perf_counter
from typing import Any, Awaitable, Callable

from app.boxes.config.api import config_box
from app.boxes.db import api as da
from app.boxes.identity.api import AccessDecision
from app.boxes.identity.errors import AuthBackendUnavailable, AuthorizationUnavailable
from app.boxes.identity.impl import rbac, security
from app.boxes.identity.impl.auth_service import Principal

logger = logging.getLogger("anzma.identity")
_TABLES = ("users", "user_sessions", "roles", "user_roles", "role_permissions", "role_scopes", "audit_log")


class IdentityImpl:
    def __init__(self, auth_disabled: bool, db, contract_version: str, config=None):
        self.auth_disabled = auth_disabled      # a plain attribute: tests switch it per case, as they did main.AUTH_DISABLED
        self.db = db
        self._version = contract_version
        self._config = config if config is not None else config_box()

    # ---- authentication (security.py, unchanged) ----
    def resolve_principal(self, token):
        return security.resolve_principal(token)

    def token_from_authorization(self, value):
        return security.token_from_authorization(value)

    def service_route_allowed(self, method, path):
        return security.service_route_allowed(method, path)

    def validate_security(self):
        security.validate_security_configuration()

    def require_service_token(self):
        if not self.auth_disabled and security.legacy_token_enabled() and len(self._config.auth().api_token) < 32:
            raise RuntimeError("ANZMA_API_TOKEN must contain at least 32 characters.")

    # ---- the scope check of one HTTP request (was the user branch of main.authenticate_user_api) ----
    async def authorize_request(self, principal: Principal, *, method: str, path: str, query_params,
                                client_ip: str | None,
                                read_json: Callable[[], Awaitable[Any]]) -> AccessDecision:
        rbac_systems = None
        denied = None
        hidden_resource = False
        permission = rbac.route_permission(method, path)
        authz = None
        try:
            with da.connect() as auth_conn:
                with auth_conn.cursor() as cur:
                    authz = rbac.load_authorization(cur, principal.user_id)
                    permission_override = None
                    if path.endswith("/status") and method == "POST":
                        try:
                            status_body = await read_json()
                        except Exception:
                            status_body = {}
                        status_value = status_body.get("status", "") if isinstance(status_body, dict) else ""
                        permission_override = ("incidents.resolve" if str(status_value).lower()
                                               == "resolved" else "incidents.ack")
                    denied = rbac.permission_denial(authz, method, path, permission_override)
                    required_permission = permission_override or (
                        "unmapped" if permission is rbac.UNMAPPED  # sentinel is not JSON-serializable
                        else ",".join(permission) if isinstance(permission, tuple) else permission
                    ) or "identity.authenticated"
                    if denied is None:
                        # From here on, only the scopes of the roles granting this route's
                        # permission count; other roles cannot widen it (review finding H3).
                        route_permissions = ([permission_override] if permission_override else
                                             list(permission) if isinstance(permission, tuple) else
                                             [permission] if isinstance(permission, str) else [])
                        if route_permissions:
                            authz = authz.for_permissions(route_permissions)

                    building_kind, building = rbac.requested_building(path, query_params)
                    system = rbac.requested_system(path, query_params)
                    building_id = None
                    if denied is None and (building or system):
                        if building_kind == "code":
                            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building,))
                            row = cur.fetchone()
                            if row is not None:
                                building_id = row["building_id"]
                            elif not authz.has_all_buildings:  # same 403 as not-permitted: no existence oracle
                                denied = "The requested data scope is not available to this account."
                        elif building_kind == "id":
                            try:
                                building_id = int(building)
                            except ValueError:
                                denied = "The requested data scope is not available to this account."
                        if denied is None and not authz.allows_scope(building_id, system):
                            denied = "The requested data scope is not available to this account."

                    if denied is None:
                        denied = rbac.scope_filter_error(authz, path, query_params, method)
                    if (denied is None and rbac.is_collection_path(path) and path != "/dashboard/filters"
                            and not authz.allows_scope(building_id, system)):
                        denied = "The requested data scope is not available to this account."

                    # Write endpoints that accept an asset ID must authorize that stored asset, not trust
                    # a client-supplied building/system label. Analytics likewise receives a trusted scope.
                    if denied is None and method == "POST" and path in {
                            "/alerts", "/events", "/api/v1/analytics/execute", "/chat"}:
                        try:
                            payload = await read_json()
                        except Exception:
                            payload = {}
                        if path in {"/alerts", "/events"}:
                            asset_id = payload.get("asset_id") if isinstance(payload, dict) else None
                            cur.execute("""SELECT l.building_id, st.code AS system_code FROM assets a
                                              JOIN system_types st USING(system_type_id)
                                              JOIN locations l USING(location_id) WHERE a.asset_id=%s""",
                                        (asset_id,))
                            asset_row = cur.fetchone()
                            if asset_row is None or not authz.allows_scope(asset_row["building_id"], asset_row["system_code"]):
                                denied = "The requested asset is not available to this account."
                        elif isinstance(payload, dict) and path == "/api/v1/analytics/execute":
                            building_code = payload.get("building_code")
                            analysis = payload.get("analysis")
                            if not authz.has_all_buildings and not building_code:
                                denied = "Select an authorized building for this analysis."
                            if building_code:
                                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
                                b_row = cur.fetchone()
                                # Unknown code: id stays None so restricted users get the same denial as for a
                                # known building they may not see; all-buildings users reach the tool's own rejection.
                                analytic_building_id = b_row["building_id"] if b_row else None
                            else:
                                analytic_building_id = None
                            if (analysis == "doors.after_hours" and not authz.has_all_systems
                                    and "ACCESS_CONTROL" not in authz.system_codes):
                                denied = "The requested analysis is outside your assigned system scope."
                            elif (analysis == "devices.offline_frequency" and not authz.has_all_systems
                                  and not authz.system_codes.intersection({"NETWORKING", "CCTV"})):
                                denied = "The requested analysis is outside your assigned system scope."
                            if denied is None and analysis == "doors.after_hours":
                                if not authz.allows_scope(analytic_building_id, "ACCESS_CONTROL"):
                                    denied = "The requested analysis is outside your assigned data scope."
                                else:
                                    rbac_systems = ["ACCESS_CONTROL"]
                            elif denied is None and analysis == "devices.offline_frequency":
                                rbac_systems = [s for s in ("NETWORKING", "CCTV")
                                    if authz.allows_scope(analytic_building_id, s)]
                                if not rbac_systems:
                                    denied = "The requested analysis is outside your assigned data scope."
                        elif isinstance(payload, dict) and path == "/chat":
                            building_code = payload.get("building_code")
                            chat_building_id = None
                            if building_code:
                                cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
                                b_row = cur.fetchone()
                                chat_building_id = b_row["building_id"] if b_row else None  # as for analytics above
                            if denied is None:
                                denied = rbac.chat_scope_error(authz, payload, chat_building_id)
                                if denied is None:
                                    message = str(payload.get("message") or "").lower()
                                    if any(term in message for term in ("door", "doors", "باب", "أبواب")):
                                        rbac_systems = ["ACCESS_CONTROL"]
                                    else:
                                        rbac_systems = [s for s in ("NETWORKING", "CCTV")
                                            if authz.allows_scope(chat_building_id, s)]

                    # Identifier endpoints are checked against the stored asset's building/system before
                    # the handler can disclose whether a record exists.
                    if denied is None:
                        resource = rbac.resource_identifier(path)
                        if resource is not None:
                            kind, ident = resource
                            if kind == "alert":
                                cur.execute("""SELECT b.building_id, st.code AS system_code
                                                  FROM alerts al JOIN assets a USING(asset_id)
                                                  JOIN system_types st USING(system_type_id)
                                                  JOIN locations l USING(location_id)
                                                  JOIN buildings b USING(building_id)
                                                 WHERE al.alert_id=%s""", (ident,))
                            elif kind == "incident":
                                cur.execute("""SELECT b.building_id
                                                  FROM incidents i JOIN locations l USING(location_id)
                                                  JOIN buildings b USING(building_id)
                                                 WHERE i.incident_id=%s""", (ident,))
                                incident_location = cur.fetchone()
                                location_allowed = bool(
                                    incident_location and authz.allows_building(incident_location["building_id"])
                                )
                                cur.execute("""SELECT DISTINCT b.building_id, st.code AS system_code
                                                  FROM incidents i JOIN alerts al USING(incident_id)
                                                  JOIN assets a USING(asset_id) JOIN system_types st USING(system_type_id)
                                                  JOIN locations l ON l.location_id=a.location_id
                                                  JOIN buildings b ON b.building_id=l.building_id
                                                 WHERE i.incident_id=%s""", (ident,))
                            else:
                                cur.execute("""SELECT l.building_id, st.code AS system_code FROM assets a
                                                  JOIN system_types st USING(system_type_id)
                                                  JOIN locations l USING(location_id) WHERE a.asset_id=%s""", (ident,))
                            rows = cur.fetchall()
                            if (not rows or any(not authz.allows_scope(row["building_id"], row["system_code"])
                                                for row in rows)
                                    or (kind == "incident" and not location_allowed)):
                                denied = "The requested record is not available to this account."
                                hidden_resource = True

                    cur.execute("""INSERT INTO audit_log
                        (actor_user_id, actor_email, action, target_type, target_id, detail, source_ip)
                        VALUES (%s,%s,%s,'api_endpoint',%s,%s::jsonb,%s)""",
                        (principal.user_id, principal.email,
                         "api.access_denied" if denied else "api.access_granted",
                         path[:255], json.dumps({"method": method, "permission": required_permission,
                                                 "reason": denied}),
                         client_ip))
                    auth_conn.commit()
        except Exception as exc:
            logger.warning("authorization lookup/audit unavailable: %s", type(exc).__name__)
            raise AuthorizationUnavailable() from exc


        return AccessDecision(denied, hidden_resource, authz, rbac_systems)

    # ---- live alerts over Socket.IO (was main._load_socket_user_authorization / _socket_alert_decision / connect) ----
    def load_socket_authorization(self, principal):
        """Recheck a user's live session and current scopes before delivering each alert batch."""
        if principal is None or principal.kind != "user" or principal.session_id is None:
            return None
        conn = None
        try:
            conn = da.connect()
            with conn.cursor() as cur:
                cur.execute("""SELECT EXISTS (
                                 SELECT 1 FROM user_sessions s JOIN users u USING(user_id)
                                  WHERE s.session_id=%s AND s.user_id=%s AND s.revoked_at IS NULL
                                    AND s.expires_at > now() AND u.status='active'
                                    AND (u.expires_at IS NULL OR u.expires_at > now())
                               ) AS live""", (principal.session_id, principal.user_id))
                if not cur.fetchone()["live"]:
                    return None
                authorization = rbac.load_authorization(cur, principal.user_id).for_permissions(["alerts.view"])
            conn.commit()
            return authorization if authorization.allows("alerts.view") else None
        finally:
            if conn is not None:
                conn.close()

    def alert_delivery_decision(self, principal, building_id: int, system_code: str) -> str:
        """Return allow, scope, revoke, or unavailable; fail closed for per-user sockets."""
        if self.auth_disabled or principal is None:
            return "allow"
        if principal.kind == "service":
            return "revoke"
        try:
            authorization = self.load_socket_authorization(principal)
        except Exception as exc:
            logger.warning("Socket.IO alert authorization unavailable: %s", type(exc).__name__)
            return "unavailable"
        if authorization is None:
            return "revoke"
        return "allow" if authorization.allows_scope(building_id, system_code) else "scope"

    async def authenticate_socket(self, auth, cookie_header):
        """The signed-in user behind a Socket.IO connection, or None (refuse). Only per-user sessions may connect."""
        token = security.socket_token_from_auth(auth, cookie_header)
        try:
            principal = self.resolve_principal(token)
        except AuthBackendUnavailable:
            return None
        if principal is None or principal.kind != "user":
            return None
        try:
            authorization = await asyncio.to_thread(self.load_socket_authorization, principal)
        except Exception as exc:
            logger.warning("Socket.IO connection authorization unavailable: %s", type(exc).__name__)
            return None
        return principal if authorization is not None else None

    # ---- scope lookups other boxes used to call on the DB box directly ----
    def building_codes(self, building_ids) -> list[str]:
        return da.get_building_codes(building_ids)

    def building_id(self, building_code: str) -> int | None:
        return da.get_building_id(building_code)

    def restrict_filter_options(self, result: dict, authorization, asset_pairs) -> dict:
        return rbac.restrict_filter_options(result, authorization, asset_pairs)

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the tables sign-in and scope read."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT " + ", ".join(f"to_regclass('public.{t}') AS {t}" for t in _TABLES))
                    row = cur.fetchone()
                missing = [t for t in _TABLES if row[t] is None]
            finally:
                conn.close()
            check = {"name": "tables", "ok": not missing, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "identity tables present" if not missing else "required tables missing"}
        except Exception as exc:
            logger.warning("identity health check failed: %s", type(exc).__name__)
            check = {"name": "tables", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        return {"box": "identity", "status": "ok" if check["ok"] else "down", "contract_version": self._version,
                "checks": [check]}
