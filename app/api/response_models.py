"""Response models of the identity and dashboard-builder routers: they type OpenAPI, they do not reshape anything.

Rules every model here follows (the JSON the API returns must stay byte-identical; ``tests/unit/test_response_models_characterisation.py``
pins it):

* ``extra="allow"`` on every model, so a field the box adds later is passed through, never dropped.
* A field is required (``x: T``) when the code always emits it, and ``T | None`` when it can be null. There are no defaults:
  a defaulted field would be *added* to bodies that do not carry it today (the routes never use ``exclude_unset`` / ``exclude_none``).
  Bodies that differ in shape are separate models (``CurrentUserResponse`` / ``CurrentAnonymousResponse``, ``AdminRoleResponse`` /
  ``AdminRoleCreatedResponse``).
* ``WireDatetime`` serializes with ``isoformat()`` (``+00:00``), the way ``jsonable_encoder`` did before; pydantic's own JSON mode
  would write ``Z``. The same is done for an unknown top-level extra that happens to be a ``datetime``.
* Names are prefixed per area (``Admin*``, ``Current*``, ``Dashboard*``) and none equals a request model name (``DashboardLayout``,
  ``WidgetSpec``, ``RoleScopeInput`` ...), because FastAPI renames both when two schemas share a name.

Handlers keep returning plain dicts; error paths return ``JSONResponse`` / raise, which bypass the model.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, PlainSerializer, WithJsonSchema, model_serializer, model_validator

WireDatetime = Annotated[
    datetime,
    PlainSerializer(lambda value: value.isoformat(), return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]
# psycopg hands an inet column over as text today; an ipaddress object would serialize to the same text.
WireInet = Annotated[Any, WithJsonSchema({"anyOf": [{"type": "string"}, {"type": "null"}]})]
# The audit ``detail`` column is JSON written by the box (an object, or null on rows without one).
WireJsonObject = Annotated[Any, WithJsonSchema({"anyOf": [{"type": "object", "additionalProperties": True}, {"type": "null"}]})]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="after")
    def _isoformat_datetime_extras(self):
        extra = self.__pydantic_extra__
        if extra:
            for key, value in extra.items():
                if isinstance(value, datetime):
                    extra[key] = value.isoformat()
        return self


# ---- GET /auth/me ----------------------------------------------------------------------------------------------------------
class CurrentUserIdentity(_Wire):
    user_id: int | None
    email: str | None
    display_name: str | None


class CurrentUserScope(_Wire):
    building_id: int | None
    building_code: str | None
    system_type_code: str | None


class CurrentUserEffectiveAccess(_Wire):
    permissions: list[str]
    scopes: list[CurrentUserScope]


class CurrentUserResponse(_Wire):
    kind: str
    user_id: int | None
    email: str | None
    display_name: str | None
    user: CurrentUserIdentity
    roles: list[str]
    effective: CurrentUserEffectiveAccess


class CurrentAnonymousResponse(_Wire):
    """Only when ANZMA_AUTH_DISABLED turns the middleware off."""
    kind: str
    auth_disabled: bool


# ---- /admin/permissions, /admin/roles --------------------------------------------------------------------------------------
class AdminPermission(_Wire):
    permission_code: str
    category: str
    description: str | None
    is_sensitive: bool


class AdminPermissionGroup(_Wire):
    category: str
    items: list[AdminPermission]


class AdminPermissionListResponse(_Wire):
    items: list[AdminPermission]
    count: int
    groups: list[AdminPermissionGroup]


class AdminRoleScope(_Wire):
    building_code: str | None
    system_type_code: str | None


class AdminRoleResponse(_Wire):
    role_id: int
    name: str
    description: str | None
    is_system: bool
    created_at: WireDatetime | None
    permission_codes: list[str]
    scopes: list[AdminRoleScope]


class AdminRoleCreatedResponse(_Wire):
    """POST /admin/roles answers without ``created_at`` (as it always did)."""
    role_id: int
    name: str
    description: str | None
    is_system: bool
    permission_codes: list[str]
    scopes: list[AdminRoleScope]


class AdminRoleListResponse(_Wire):
    items: list[AdminRoleResponse]
    count: int
    permission_catalogue: list[AdminPermission]


class AdminRoleDeletedResponse(_Wire):
    status: str
    role_id: int


# ---- /admin/scope-options, /admin/users/{id}/access ------------------------------------------------------------------------
class AdminScopeBuilding(_Wire):
    building_id: int
    building_code: str | None
    name: str | None


class AdminScopeSystemType(_Wire):
    code: str


class AdminScopeOptionsResponse(_Wire):
    buildings: list[AdminScopeBuilding]
    system_types: list[AdminScopeSystemType]


class AdminUserPersonalAccess(_Wire):
    permission_codes: list[str]
    scopes: list[AdminRoleScope]


class AdminUserEffectiveAccess(_Wire):
    permissions: list[str]
    scopes: list[AdminRoleScope]


class AdminUserAccessResponse(_Wire):
    role_ids: list[int]
    personal: AdminUserPersonalAccess
    effective: AdminUserEffectiveAccess


# ---- /admin/users ------------------------------------------------------------------------------------------------------------
class AdminUserRoleRef(_Wire):
    role_id: int
    name: str


class AdminUserResponse(_Wire):
    user_id: int
    email: str
    display_name: str | None
    status: str
    expires_at: WireDatetime | None
    created_at: WireDatetime | None
    last_login_at: WireDatetime | None
    roles: list[AdminUserRoleRef]
    can_disable: bool
    can_delete: bool
    disabled_at: WireDatetime | None
    dashboards_owned: int = 0    # deleting the account deletes these dashboards
    dashboards_shared: int = 0   # ...of which this many are shared with others


class AdminUserListResponse(_Wire):
    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int
    next_offset: int | None


class AdminUserPersonalAccessRemoved(_Wire):
    roles: int
    permissions: int
    scopes: int


class AdminUserRemovedCounts(_Wire):
    sessions: int
    tokens: int
    layouts: int
    role_assignments: int
    dashboards: int = 0
    dashboards_shared: int = 0
    dashboard_shares: int = 0
    personal_access: AdminUserPersonalAccessRemoved


class AdminUserDeletedResponse(_Wire):
    status: str
    user_id: int
    removed: AdminUserRemovedCounts


# ---- invitations and password reset (the links are secrets: modelled as returned, see docs/ADMIN_API.md) -------------------
class AdminInvitationCreatedResponse(_Wire):
    user_id: int
    status: str
    invite_url: str
    expires_at: str
    email_status: str


class AdminAccountLinkResponse(_Wire):
    """POST /admin/users/{id}/invitation/resend and /password-reset."""
    user_id: int
    status: str
    url: str
    expires_at: str
    email_status: str


class AdminInvitationRevokedResponse(_Wire):
    status: str


# ---- /admin/audit ------------------------------------------------------------------------------------------------------------
class AdminAuditEvent(_Wire):
    audit_id: int
    occurred_at: WireDatetime
    actor_user_id: int | None
    actor_email: str | None
    action: str
    target_type: str | None
    target_id: str | None
    detail: WireJsonObject
    source_ip: WireInet


class AdminAuditListResponse(_Wire):
    items: list[AdminAuditEvent]
    total: int
    limit: int
    offset: int
    next_offset: int | None


# ---- /api/v1/dashboard -------------------------------------------------------------------------------------------------------
class DashboardWidgetScope(_Wire):
    building_id: int | None
    building_code: str | None
    system_type: str | None


class DashboardWidgetCatalogueItem(_Wire):
    widget_id: str
    title: str
    required_permission: str
    scopes: list[DashboardWidgetScope]


class DashboardWidgetsResponse(_Wire):
    widgets: list[DashboardWidgetCatalogueItem]


class DashboardLayoutWidgetPlacement(_Wire):
    widget_id: str
    instance_id: str | None = None   # version 2 layouts; a version 1 layout has none (the widget type was its identity)
    x: int
    y: int
    w: int
    h: int
    config: dict[str, Any]

    @model_serializer(mode="wrap")
    def _omit_absent_instance_id(self, handler):
        out = handler(self)
        if out.get("instance_id") is None:   # version 1 placements keep their original wire shape
            out.pop("instance_id", None)
        return out


class DashboardLayoutDocument(_Wire):
    version: int
    theme: str
    widgets: list[DashboardLayoutWidgetPlacement]
    filters: dict[str, Any] | None = None   # version 2: the dashboard's saved filters (hours, building_code, system_type)

    @model_serializer(mode="wrap")
    def _omit_absent_filters(self, handler):
        out = handler(self)
        if out.get("filters") is None:   # version 1 documents keep their original wire shape
            out.pop("filters", None)
        return out


class DashboardLayoutResponse(_Wire):
    """GET /layout, PUT /layout, POST /layout/restore-default. ``source`` is "user" or "role_default"."""
    layout: DashboardLayoutDocument
    source: str


class DashboardDefaultLayoutResponse(_Wire):
    layout: DashboardLayoutDocument


class DashboardSummary(_Wire):
    """A dashboard the caller can open (no layout). ``access`` is the caller's own: owner, edit or view. ``is_default`` is the
    caller's own default. ``version`` is the layout version to send back as If-Match. ``shared_with_count`` is only for the owner."""
    dashboard_id: int
    name: str
    description: str | None
    is_default: bool
    created_at: str
    updated_at: str
    access: str = "owner"
    owner_user_id: int | None = None
    owner_name: str | None = None
    version: int = 1
    shared_with_count: int | None = None


class DashboardListResponse(_Wire):
    """GET /dashboards. ``default_dashboard_id`` is null while the caller still follows the role default (no stored dashboard)."""
    dashboards: list[DashboardSummary]
    default_dashboard_id: int | None
    max_dashboards: int


class DashboardDetailResponse(_Wire):
    """One dashboard with its layout, already filtered by the caller's own permissions and data scope."""
    dashboard: DashboardSummary
    layout: DashboardLayoutDocument
    hidden_widget_count: int = 0   # stored widgets this caller may not see (neutral notice only; never says which)


class DashboardDeleteResponse(_Wire):
    deleted_dashboard_id: int
    default_dashboard_id: int | None


class DashboardGrant(_Wire):
    grant_id: int
    grantee_type: str   # user | role
    grantee_id: int
    name: str | None
    email: str | None = None
    access: str         # view | edit
    created_at: str


class DashboardGrantsResponse(_Wire):
    grants: list[DashboardGrant]
    max_grants: int


class DashboardShareUser(_Wire):
    user_id: int
    display_name: str
    email: str


class DashboardShareRole(_Wire):
    role_id: int
    name: str   # nothing else: never members, scope or permissions


class DashboardShareTargetsResponse(_Wire):
    users: list[DashboardShareUser]
    roles: list[DashboardShareRole]
