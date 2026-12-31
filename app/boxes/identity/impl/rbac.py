"""Role permission and data-scope checks for authenticated Core API requests.

The database is the source of truth: permissions and scopes come from the active
user's assigned roles. A missing permission or an empty scope denies. Each permission
applies only within the scopes of the roles that grant it (`permission_scopes`), so
two roles never combine into access that neither grants on its own.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Iterable


@dataclass(frozen=True)
class Scope:
    building_id: int | None
    system_type_code: str | None
    # Display only (GET /auth/me). Not part of equality, hashing, ordering or allows_scope:
    # building_id stays the one identity of a building. None for "all buildings" (and when unknown).
    building_code: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Authorization:
    user_id: int
    email: str
    permissions: frozenset[str]
    scopes: tuple[Scope, ...]
    role_names: tuple[str, ...] = ()
    # permission -> scopes of the roles that carry it. None (hand-built objects) means
    # every scope applies to every permission, the previous behaviour.
    permission_scopes: dict[str, tuple[Scope, ...]] | None = field(default=None, compare=False, repr=False)

    def for_permissions(self, permissions: Iterable[str]) -> "Authorization":
        """This authorization limited to the scopes of the roles granting these permissions.

        Used once the route's permission is known, so every later scope check for the
        request sees only the scopes that permission was granted with.
        """
        if self.permission_scopes is None:
            return self
        wanted = set(permissions) | {"*"}
        scopes = {scope for code in wanted for scope in self.permission_scopes.get(code, ())}
        return replace(self, scopes=tuple(sorted(scopes, key=lambda s: (s.building_id or -1,
                                                                         s.system_type_code or ""))))

    def allows(self, permission: str) -> bool:
        return "*" in self.permissions or permission in self.permissions

    def allows_scope(self, building_id: int | None, system_code: str | None) -> bool:
        # Empty scope list is deliberately deny-all. Each row is one authorized
        # pair; NULL on a dimension means that dimension is unrestricted.
        return any((scope.building_id is None or
                    (building_id is not None and scope.building_id == building_id))
                   and (scope.system_type_code is None or
                        (system_code is not None and scope.system_type_code == system_code))
                   for scope in self.scopes)

    def allows_building(self, building_id: int | None) -> bool:
        """Whether the incident's own location is visible, independent of alert system."""
        return building_id is not None and any(
            scope.building_id is None or scope.building_id == building_id for scope in self.scopes
        )

    @property
    def has_all_buildings(self) -> bool:
        return any(scope.building_id is None for scope in self.scopes)

    @property
    def has_all_systems(self) -> bool:
        return any(scope.system_type_code is None for scope in self.scopes)

    @property
    def is_unrestricted(self) -> bool:
        """One role row covers every building and every system. Two partial rows never add up to this."""
        return any(s.building_id is None and s.system_type_code is None for s in self.scopes)

    @property
    def system_codes(self) -> frozenset[str]:
        return frozenset(s.system_type_code for s in self.scopes if s.system_type_code is not None)

    @property
    def building_ids(self) -> frozenset[int]:
        return frozenset(s.building_id for s in self.scopes if s.building_id is not None)


def restrict_filter_options(result: dict, authz: Authorization, asset_pairs) -> dict:
    """Limit dashboard selectors to actual building/system pairs granted to this user."""
    if authz.is_unrestricted:
        return result
    allowed_pairs = {(row["building_id"], row["system_code"]) for row in asset_pairs
                     if authz.allows_scope(row["building_id"], row["system_code"])}
    result["buildings"] = [row for row in result.get("buildings", [])
                            if any(building_id == row["building_id"] for building_id, _ in allowed_pairs)]
    result["systems"] = [dict(row, assets=None) for row in result.get("systems", [])
                          if any(system_code == row["code"] for _, system_code in allowed_pairs)]
    # A global system count can reveal assets from a building-specific scope combination.
    result["data_start"] = None
    result["data_end_exclusive"] = None
    return result


def load_authorization(cur, user_id: int) -> Authorization:
    """Load effective permissions and scopes with one DB query; no row means fail closed."""
    cur.execute("""SELECT DISTINCT p.permission_code, rs.scope_id, rs.building_id, rs.system_type_code,
                             b.building_code, u.email, r.name AS role_name
                      FROM users u
                      JOIN user_roles ur USING (user_id)
                      JOIN roles r USING (role_id)
                      LEFT JOIN role_permissions rp USING (role_id)
                      LEFT JOIN permissions p USING (permission_code)
                      LEFT JOIN role_scopes rs USING (role_id)
                      LEFT JOIN buildings b ON b.building_id = rs.building_id
                     WHERE u.user_id=%s AND u.status='active'
                       AND (u.expires_at IS NULL OR u.expires_at > now())""", (user_id,))
    rows = cur.fetchall()
    if not rows:
        return Authorization(user_id, "", frozenset(), (), ())
    permissions = frozenset(row["permission_code"] for row in rows if row["permission_code"])
    scopes = tuple(sorted({Scope(row["building_id"], row["system_type_code"], row.get("building_code"))
                           for row in rows if row["scope_id"] is not None},
                          key=lambda s: (s.building_id or -1, s.system_type_code or "")))
    # Each row pairs a permission with a scope of the same role, so this keeps them together.
    by_permission: dict[str, set[Scope]] = {}
    for row in rows:
        if row["permission_code"] and row["scope_id"] is not None:
            by_permission.setdefault(row["permission_code"], set()).add(
                Scope(row["building_id"], row["system_type_code"], row.get("building_code")))
    permission_scopes = {code: tuple(found) for code, found in by_permission.items()}
    role_names = tuple(sorted({row["role_name"] for row in rows if row.get("role_name")} , key=str.lower))
    return Authorization(user_id, rows[0]["email"], permissions, scopes, role_names, permission_scopes)


# Exact HTTP surface policy. New operational routes must be added here; unknown
# authenticated routes fail closed in the middleware.
_POLICIES = (
    ("GET", re.compile(r"^/(?:accept-invite|accept-invitation|reset-password)$"), None),
    ("POST", re.compile(r"^/auth/(?:accept-invite|reset-password|forgot-password)$"), None),
    ("GET", re.compile(r"^/auth/me$"), None),
    ("POST", re.compile(r"^/auth/change-password$"), None),   # any signed-in user, no permission (like /auth/me)
    ("POST", re.compile(r"^/support/ask$"), None),            # "Ask Anzma": any signed-in user
    ("GET", re.compile(r"^/setup$"), "sources.manage"),
    ("GET", re.compile(r"^/dashboard/(?:filters|summary|overview|trends)$"), "dashboard.view"),
    ("GET", re.compile(r"^/dashboard/equipment-health$"), "equipment.view"),
    ("GET", re.compile(r"^/alerts$"), "alerts.view"),
    ("GET", re.compile(r"^/alerts/\d+$"), "alerts.view"),
    ("POST", re.compile(r"^/alerts/\d+/explain$"), "alerts.explain"),
    ("POST", re.compile(r"^/alerts/run$"), "alerts.run_detection"),
    ("POST", re.compile(r"^/alerts$"), "alerts.run_detection"),
    ("GET", re.compile(r"^/incidents$"), "incidents.view"),
    ("GET", re.compile(r"^/incidents/\d+(?:/evidence)?$"), "incidents.view"),
    ("POST", re.compile(r"^/incidents/\d+/status$"), ("incidents.ack", "incidents.resolve")),
    ("GET", re.compile(r"^/chat/questions$"), "chat.use"),
    ("POST", re.compile(r"^/chat$"), "chat.use"),
    ("POST", re.compile(r"^/api/v1/analytics/execute$"), "analytics.run"),
    ("GET", re.compile(r"^/api/v1/alerts/stream(?:/latest)?$"), "alerts.view"),
    ("GET", re.compile(r"^/api/v1/(?:freshness|sources/liveness|data-gaps)$"), "sources.view"),
    ("GET", re.compile(r"^/api/v1/dashboard/(?:widgets|layout|layout/default)$"), None),
    ("PUT", re.compile(r"^/api/v1/dashboard/layout$"), "dashboard.customize"),
    ("POST", re.compile(r"^/api/v1/dashboard/layout/restore-default$"), "dashboard.customize"),
    ("PUT", re.compile(r"^/api/v1/dashboard/layout/default/\d+$"), "roles.manage"),
    # Multiple dashboards: reading one's own dashboards needs only a signed-in user (each widget is still filtered by the
    # caller's own permissions and scope); every change needs dashboard.customize, and the handler checks it again.
    ("GET", re.compile(r"^/api/v1/dashboard/dashboards(?:/\d+)?$"), None),
    # Sharing (Phase 3): the owner shares with dashboard.share; the handlers also check ownership and the recipients.
    ("GET", re.compile(r"^/api/v1/dashboard/dashboards/share-targets$"), "dashboard.share"),
    ("GET", re.compile(r"^/api/v1/dashboard/dashboards/\d+/grants$"), "dashboard.share"),
    ("PUT", re.compile(r"^/api/v1/dashboard/dashboards/\d+/grants$"), "dashboard.share"),
    ("POST", re.compile(r"^/api/v1/dashboard/dashboards$"), "dashboard.customize"),
    ("PATCH", re.compile(r"^/api/v1/dashboard/dashboards/\d+$"), "dashboard.customize"),
    ("DELETE", re.compile(r"^/api/v1/dashboard/dashboards/\d+$"), "dashboard.customize"),
    ("PUT", re.compile(r"^/api/v1/dashboard/dashboards/\d+/layout$"), "dashboard.customize"),
    ("POST", re.compile(r"^/api/v1/dashboard/dashboards/\d+/reset$"), "dashboard.customize"),
    # Choosing one's own default is not customizing: a viewer of a shared dashboard may do it. The handler requires
    # dashboard.customize again when the dashboard is the caller's own.
    ("POST", re.compile(r"^/api/v1/dashboard/dashboards/\d+/default$"), None),
    ("POST", re.compile(r"^/api/v1/connectors/test-connection$"), "connectors.test"),
    ("GET", re.compile(r"^/api/v1/connectors(?:/manifests|/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/(?:status|mapping-review))?$"), "sources.view"),
    ("GET", re.compile(r"^/api/v1/discovery/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/(?:tree|gaps)$"), "sources.view"),
    ("POST", re.compile(r"^/api/v1/discovery/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/(?:discover-now|placements|safety-confirmations)$"), "sources.manage"),
    ("GET", re.compile(r"^/api/v1/estate$"), "dashboard.view"),
    ("GET", re.compile(r"^/api/v1/estate/tree$"), "equipment.view"),   # the merged tree is asset detail, like the node list
    ("GET", re.compile(r"^/api/v1/estate/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/nodes$"), "equipment.view"),   # the node list is asset detail (owner, 2026-12-21)
    # Guided BMS connection setup: view = sources.view, change = sources.manage, test = connectors.test
    ("GET", re.compile(r"^/api/v1/bms-connections(?:/profiles|/[0-9a-fA-F-]{36})?$"), "sources.view"),
    ("POST", re.compile(r"^/api/v1/bms-connections$"), "sources.manage"),
    ("PUT", re.compile(r"^/api/v1/bms-connections/[0-9a-fA-F-]{36}$"), "sources.manage"),
    ("DELETE", re.compile(r"^/api/v1/bms-connections/[0-9a-fA-F-]{36}$"), "sources.manage"),
    ("POST", re.compile(r"^/api/v1/bms-connections/[0-9a-fA-F-]{36}/test$"), "connectors.test"),
    ("POST", re.compile(r"^/events$"), "sources.manage"),
    ("POST", re.compile(r"^/admin/users/invitations$"), "users.manage"),
    ("POST", re.compile(r"^/admin/users/\d+/invitation/resend$"), "users.manage"),
    ("DELETE", re.compile(r"^/admin/users/\d+/invitation$"), "users.manage"),
    ("POST", re.compile(r"^/admin/users/\d+/password-reset$"), "users.manage"),
    ("GET", re.compile(r"^/admin/scope-options$"), "users.manage"),
    ("GET", re.compile(r"^/admin/users/\d+/access$"), "users.manage"),
    ("PUT", re.compile(r"^/admin/users/\d+/access$"), "users.manage"),
    ("GET", re.compile(r"^/admin/permissions$"), "roles.manage"),
    ("GET", re.compile(r"^/admin/roles$"), "roles.manage"),
    ("POST", re.compile(r"^/admin/roles$"), "roles.manage"),
    ("PATCH", re.compile(r"^/admin/roles/\d+$"), "roles.manage"),
    ("DELETE", re.compile(r"^/admin/roles/\d+$"), "roles.manage"),
    ("GET", re.compile(r"^/admin/users$"), "users.manage"),
    ("GET", re.compile(r"^/admin/users/\d+$"), "users.manage"),
    ("PATCH", re.compile(r"^/admin/users/\d+$"), "users.manage"),
    ("POST", re.compile(r"^/admin/users/\d+/(?:disable|enable)$"), "users.manage"),
    ("DELETE", re.compile(r"^/admin/users/\d+$"), "users.manage"),
    ("GET", re.compile(r"^/admin/audit$"), "audit.view"),
    ("GET", re.compile(r"^/teams/people$"), "teams.manage"),
    ("GET", re.compile(r"^/teams(?:/(?:roles|options|coverage))?$"), "teams.manage"),
    ("POST", re.compile(r"^/teams$"), "teams.manage"),
    ("PATCH", re.compile(r"^/teams/\d+$"), "teams.manage"),
    ("DELETE", re.compile(r"^/teams/\d+$"), "teams.manage"),
    # Device problems: reads are scoped per device by the handler's box; solve / remove is for administrators.
    ("GET", re.compile(r"^/devices/(?:problems|\d+/history)$"), "equipment.view"),
    ("POST", re.compile(r"^/devices/\d+/review$"), "tickets.manage"),
    ("POST", re.compile(r"^/devices/\d+/ticket$"), "tickets.create"),
    ("GET", re.compile(r"^/tickets/options$"), "tickets.create"),
    ("GET", re.compile(r"^/tickets(?:/\d+)?$"), "tickets.view"),
    ("POST", re.compile(r"^/tickets$"), "tickets.create"),
    # Who may do what on one ticket is the Tickets box's rule; resolving an incident ticket also checks incidents.resolve there.
    ("POST", re.compile(r"^/tickets/\d+/(?:start|assign|resolve|confirm|due|hand-over|send-back|move|reopen|solution|messages)$"), "tickets.view"),
)


def holds_pairs(authz: Authorization, pairs: Iterable[tuple[str, int | None, str | None]]) -> bool:
    """Whether the actor holds each (permission, building_id, system) in that very scope (the rule at the top of this file)."""
    return all(authz.for_permissions([code]).allows_scope(building_id, system) for code, building_id, system in pairs)


def vendor_protected(cur, actor_id: int, target_user_id: int | None = None) -> bool:
    """Whether the target (None = any account) is an Anzma support account and the actor is not one."""
    cur.execute("""SELECT 1 AS protected FROM users t
                    WHERE t.is_vendor AND t.user_id = COALESCE(%s, t.user_id)
                      AND NOT EXISTS (SELECT 1 FROM users a WHERE a.user_id=%s AND a.is_vendor) LIMIT 1""",
                (target_user_id, actor_id))
    return cur.fetchone() is not None


def target_within_actor(cur, target_user_id: int, authz: Authorization) -> bool:
    """Whether the actor already holds every permission and scope of the target account.

    Account actions such as password-reset links, invitation resends and profile edits
    must not let a delegated manager act on an account that outranks them. Every role the
    target holds counts, whatever the target's status, so a pending administrator is
    protected too. An Anzma support account is within reach of another one only.
    """
    if vendor_protected(cur, authz.user_id, target_user_id):
        return False
    cur.execute("""SELECT DISTINCT rp.permission_code
                     FROM user_roles ur JOIN role_permissions rp USING (role_id)
                    WHERE ur.user_id=%s""", (target_user_id,))
    target_permissions = {row["permission_code"] for row in cur.fetchall()}
    if "*" not in authz.permissions and not target_permissions.issubset(authz.permissions):
        return False
    cur.execute("""SELECT DISTINCT rs.building_id, rs.system_type_code
                     FROM user_roles ur JOIN role_scopes rs USING (role_id)
                    WHERE ur.user_id=%s""", (target_user_id,))
    if not all(authz.allows_scope(row["building_id"], row["system_type_code"]) for row in cur.fetchall()):
        return False
    cur.execute("""SELECT DISTINCT rp.permission_code, rs.building_id, rs.system_type_code
                     FROM user_roles ur JOIN role_permissions rp USING (role_id) JOIN role_scopes rs USING (role_id)
                    WHERE ur.user_id=%s""", (target_user_id,))
    return holds_pairs(authz, [(row["permission_code"], row["building_id"], row["system_type_code"])
                               for row in cur.fetchall()])


def route_permission(method: str, path: str) -> str | None | object:
    """Return permission, None for authenticated identity-only route, or UNMAPPED."""
    for route_method, pattern, permission in _POLICIES:
        if route_method == method.upper() and pattern.fullmatch(path):
            return permission
    return UNMAPPED


def require(permission: str):
    """Build the permission guard used by the centralized route-policy middleware."""
    def guard(authz: Authorization) -> str | None:
        return None if authz.allows(permission) else "This account does not have permission for this action."
    return guard


def permission_denial(authz: Authorization, method: str, path: str,
                     permission_override: str | None = None) -> str | None:
    """Shared route-level allow/deny check used by middleware and role matrix tests."""
    policy = route_permission(method, path)
    if policy is UNMAPPED:
        return "API endpoint has no registered permission policy."
    if permission_override is not None:
        return require(permission_override)(authz)
    if policy is None:
        return None
    if isinstance(policy, tuple):
        return None if any(require(item)(authz) is None for item in policy) else \
            "This account does not have permission for this action."
    return require(policy)(authz)


UNMAPPED = object()


# Handlers that read `system_type` and apply it in SQL. Source liveness is deliberately absent (one
# source can feed several systems); the alert streams and /dashboard/filters do not read it either.
SYSTEM_FILTER_ROUTES = frozenset({"/dashboard/summary", "/dashboard/overview", "/dashboard/trends",
                                  "/dashboard/equipment-health", "/alerts", "/incidents", "/api/v1/freshness",
                                  "/api/v1/data-gaps"})


def normalize_system(value: str | None) -> str | None:
    if not value:
        return None
    return {"NETWORK": "NETWORKING", "ACCESS": "ACCESS_CONTROL"}.get(value.upper(), value.upper())


def requested_system(path: str, query_params) -> str | None:
    """The system the handler's SQL will really filter by; None when the handler ignores `system_type`.

    Returning a selector the handler ignores would make the scope pair check pass on a filter that
    never narrows the data (mixed-scope liveness leak, step 3c).
    """
    if path not in SYSTEM_FILTER_ROUTES:
        return None
    return normalize_system(query_params.get("system_type"))


def requested_building(path: str, query_params) -> tuple[str | None, str | None]:
    """Return (kind, value) only for selectors the target handler actually consumes."""
    if path == "/dashboard/summary":
        value = query_params.get("building_id")
        return ("id", value) if value not in (None, "") else (None, None)
    if path in {"/api/v1/freshness", "/api/v1/sources/liveness", "/api/v1/data-gaps"}:
        value = query_params.get("building") or query_params.get("building_code")
        return ("code", value) if value not in (None, "") else (None, None)
    if path in {"/dashboard/overview", "/dashboard/trends", "/dashboard/equipment-health",
                "/alerts", "/incidents"}:
        value = query_params.get("building")
        return ("code", value) if value not in (None, "") else (None, None)
    return None, None


def is_collection_path(path: str) -> bool:
    return path in {"/dashboard/filters", "/dashboard/summary", "/dashboard/overview", "/dashboard/trends",
                    "/dashboard/equipment-health", "/alerts", "/incidents", "/api/v1/freshness",
                    "/api/v1/sources/liveness", "/api/v1/data-gaps", "/api/v1/alerts/stream",
                    "/api/v1/alerts/stream/latest"}


def scope_filter_error(authz: Authorization, path: str, query_params, method: str = "GET") -> str | None:
    """Reject broad collection reads when the endpoint cannot enforce the role's scope.

    Scope-aware clients may narrow by building_code/building and system. Routes
    without those filters fail closed for restricted roles until given a scope.
    """
    _, building = requested_building(path, query_params)
    system = requested_system(path, query_params)
    if building and not authz.has_all_buildings:
        # Building-code -> ID resolution is done below in middleware's DB check.
        pass
    if system and authz.system_codes and system not in authz.system_codes:
        return "The requested system is outside your assigned scope."
    # These routes have no server-side filter for a restricted role today.
    # Deny instead of guessing a filter, because a client-supplied selector is
    # not protection unless the SQL consumes it.
    if path in {"/api/v1/alerts/stream", "/api/v1/alerts/stream/latest"}:
        if not authz.is_unrestricted:
            return "This endpoint does not yet support your assigned data scope."
    if method.upper() == "POST" and path == "/alerts/run" and not authz.is_unrestricted:
        return "This action is not available for a restricted scope."
    if path == "/admin/audit" and not authz.is_unrestricted:
        return "Audit listing does not support this restricted data scope."
    if is_collection_path(path) and path != "/dashboard/filters":
        if not authz.has_all_buildings and not building:
            return "Select an authorized building to view this data."
        if not authz.has_all_systems and not system:
            return "Select an authorized system to view this data."
    return None


def chat_scope_error(authz: Authorization, payload: dict, building_id: int | None = None) -> str | None:
    """Only allow constrained chat through the deterministic, building-filtered analytics path."""
    if authz.is_unrestricted:
        return None
    building = payload.get("building_code")
    if not authz.has_all_buildings and not building:
        return "Select an authorized building before using chat."
    text = str(payload.get("message") or "").lower()
    if any(term in text for term in ("door", "doors", "باب", "أبواب")):
        if not authz.allows_scope(building_id, "ACCESS_CONTROL"):
            return "The requested chat topic is outside your assigned system scope."
        return None
    if any(term in text for term in ("offline", "غير متصل", "انقطاع")):
        if not any(authz.allows_scope(building_id, system) for system in ("NETWORKING", "CCTV")):
            return "The requested chat topic is outside your assigned system scope."
        return None
    return "This chat question cannot be safely scoped to your assigned systems."


def resource_identifier(path: str) -> tuple[str, int] | None:
    match = re.fullmatch(r"/alerts/(\d+)(?:/explain)?", path)
    if match:
        return "alert", int(match.group(1))
    match = re.fullmatch(r"/incidents/(\d+)(?:/evidence|/status)?", path)
    if match:
        return "incident", int(match.group(1))
    return None
