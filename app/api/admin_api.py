"""Administrative role, user, and audit APIs over the existing RBAC schema. HTTP edge of the Identity box (step 22d): each handler checks
the caller's permission on ``request.state`` (set by the auth middleware), calls ``IdentityAPI`` and returns its result; the SQL, the
audit inserts and the safety rules are in the box (``impl/admin.py``). A refusal is ``IdentityRefusal``, mapped to the same JSON by
``auth_middleware.RefusalRoute``."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from app.api.auth_middleware import RefusalRoute, error_response as _error
from app.api.response_models import (
    AdminAuditListResponse, AdminPermissionListResponse, AdminRoleCreatedResponse, AdminRoleDeletedResponse,
    AdminRoleListResponse, AdminRoleResponse, AdminScopeOptionsResponse, AdminUserAccessResponse,
    AdminUserDeletedResponse, AdminUserListResponse, AdminUserResponse,
)
from app.boxes.identity.api import IdentityAPI


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class RoleScopeInput(BaseModel):
    building_code: str | None = None
    system_type_code: str | None = None


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    permission_codes: list[str] | None = None
    scopes: list[RoleScopeInput] | None = None


class UserUpdate(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    display_name: str | None = Field(default=None, max_length=200)
    status: str | None = None
    expires_at: datetime | None = None
    role_ids: list[int] | None = None


class DeleteUserConfirmation(BaseModel):
    # Any lets the endpoint return its stable confirmation error for missing or non-string values.
    confirm_email: Any = None


class PersonalAccessInput(BaseModel):
    permission_codes: list[str]
    scopes: list[RoleScopeInput]


class UserAccessUpdate(BaseModel):
    role_ids: list[int]
    personal: PersonalAccessInput


def _actor(request: Request, permission: str):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None or principal.kind != "user" or authz is None or not authz.allows(permission):
        return None
    return principal, authz


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def create_router(identity: IdentityAPI) -> APIRouter:
    router = APIRouter(route_class=RefusalRoute)

    @router.get("/admin/permissions", response_model=AdminPermissionListResponse)
    def list_permissions(request: Request):
        if _actor(request, "roles.manage") is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
        return identity.admin_list_permissions()

    @router.get("/admin/roles", response_model=AdminRoleListResponse)
    def list_roles(request: Request):
        if _actor(request, "roles.manage") is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
        return identity.admin_list_roles()

    @router.post("/admin/roles", response_model=AdminRoleCreatedResponse)
    def create_role(body: RoleCreate, request: Request):
        actor = _actor(request, "roles.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
        principal, _ = actor
        return identity.admin_create_role(principal, body.name, body.description, _ip(request))

    @router.patch("/admin/roles/{role_id}", response_model=AdminRoleResponse)
    def update_role(role_id: int, body: RoleUpdate, request: Request):
        actor = _actor(request, "roles.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
        principal, authz = actor
        changes = body.model_dump(exclude_unset=True)
        scopes = [scope.model_dump() for scope in (body.scopes or [])]
        return identity.admin_update_role(principal, authz, role_id, changes, scopes, _ip(request))

    @router.delete("/admin/roles/{role_id}", response_model=AdminRoleDeletedResponse)
    def delete_role(role_id: int, request: Request):
        actor = _actor(request, "roles.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
        principal, _ = actor
        return identity.admin_delete_role(principal, role_id, _ip(request))

    @router.get("/admin/scope-options", response_model=AdminScopeOptionsResponse)
    def scope_options(request: Request):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
        _, authz = actor
        return identity.admin_scope_options(authz)

    @router.get("/admin/users/{user_id}/access", response_model=AdminUserAccessResponse)
    def get_user_access(user_id: int, request: Request):
        if _actor(request, "users.manage") is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
        return identity.admin_get_user_access(user_id)

    @router.put("/admin/users/{user_id}/access", response_model=AdminUserAccessResponse)
    def put_user_access(user_id: int, body: UserAccessUpdate, request: Request):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
        principal, authz = actor
        return identity.admin_put_user_access(principal, authz, user_id, body.role_ids, body.personal.permission_codes,
                                              [scope.model_dump() for scope in body.personal.scopes], _ip(request))

    @router.get("/admin/users", response_model=AdminUserListResponse)
    def list_users(request: Request, q: str | None = None, status: str | None = None,
                   limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, _ = actor
        return identity.admin_list_users(principal, q, status, limit, offset)

    @router.get("/admin/users/{user_id}", response_model=AdminUserResponse)
    def get_user(user_id: int, request: Request):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, _ = actor
        return identity.admin_get_user(principal, user_id)

    @router.patch("/admin/users/{user_id}", response_model=AdminUserResponse)
    def update_user(user_id: int, body: UserUpdate, request: Request):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, authz = actor
        return identity.admin_update_user(principal, authz, user_id, body.model_dump(exclude_unset=True), _ip(request))

    @router.post("/admin/users/{user_id}/disable", response_model=AdminUserResponse)
    def disable_user(user_id: int, request: Request):
        """Reversible, idempotent access removal; PATCH remains the canonical implementation."""
        return update_user(user_id, UserUpdate(status="disabled"), request)

    @router.post("/admin/users/{user_id}/enable", response_model=AdminUserResponse)
    def enable_user(user_id: int, request: Request):
        """Restore the user's unchanged roles and scopes by setting status back to active."""
        return update_user(user_id, UserUpdate(status="active"), request)

    @router.delete("/admin/users/{user_id}", response_model=AdminUserDeletedResponse)
    def delete_user(user_id: int, request: Request, body: DeleteUserConfirmation | None = None):
        actor = _actor(request, "users.manage")
        if actor is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
        principal, authz = actor
        return identity.admin_delete_user(principal, authz, user_id, body.confirm_email if body is not None else None, _ip(request))

    @router.get("/admin/audit", response_model=AdminAuditListResponse)
    def list_audit(request: Request, action: str | None = None, actor_user_id: int | None = None,
                   target_type: str | None = None, target_id: str | None = None,
                   occurred_after: datetime | None = None, occurred_before: datetime | None = None,
                   exclude_action: list[Annotated[str, Query(min_length=1, max_length=100)]] | None = Query(default=None, max_length=10),
                   limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
        if _actor(request, "audit.view") is None:
            return _error(403, "AUTH_FORBIDDEN", "This account cannot view the audit log.")
        return identity.admin_list_audit(action, actor_user_id, target_type, target_id, occurred_after, occurred_before,
                                         limit, offset, exclude_action)

    return router
