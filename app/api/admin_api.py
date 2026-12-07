"""Administrative role, user, and audit APIs over the existing RBAC schema."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse

from app.domain import auth_service, rbac
from app.security import AuthBackendUnavailable, db_error_types, default_connection

router = APIRouter()
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LAST_ADMIN_LOCK = "SELECT pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'))"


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


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": {"code": code, "message": message}})


def _actor(request: Request, permission: str):
    principal = getattr(request.state, "principal", None)
    authz = getattr(request.state, "authorization", None)
    if principal is None or principal.kind != "user" or authz is None or not authz.allows(permission):
        return None
    return principal, authz


def _audit(cur, principal, *, action: str, target_type: str, target_id: int | str,
           detail: dict[str, Any], source_ip: str | None) -> None:
    cur.execute("""INSERT INTO audit_log
                   (actor_user_id,actor_email,action,target_type,target_id,detail,source_ip)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (principal.user_id, principal.email, action, target_type, str(target_id),
                 json.dumps(jsonable_encoder(detail)), source_ip))


def _set_audit_actor(cur, principal) -> None:
    """Provide row-level RBAC audit triggers with the authenticated API actor."""
    cur.execute("SELECT set_config('anzma.audit_actor_user_id',%s,true), set_config('anzma.audit_actor_email',%s,true)",
                (str(principal.user_id), principal.email))


def _failure(exc: Exception):
    if isinstance(exc, AuthBackendUnavailable) or isinstance(exc, db_error_types()):
        return _error(503, "ADMIN_DATABASE_UNAVAILABLE", "The administration database is unavailable.")
    state = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    if state == "23505":
        return _error(409, "ADMIN_CONFLICT", "The requested value conflicts with an existing record.")
    if state == "23000" and "last active administrator" in str(exc).lower():
        return _error(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be disabled or deleted.")
    raise exc


def _scope_rows(cur, role_id: int) -> list[dict]:
    cur.execute("""SELECT b.building_code, rs.system_type_code
                     FROM role_scopes rs LEFT JOIN buildings b USING(building_id)
                    WHERE rs.role_id=%s ORDER BY b.building_code NULLS FIRST, rs.system_type_code NULLS FIRST""",
                (role_id,))
    return cur.fetchall()


def _permission_rows(cur, role_id: int) -> list[str]:
    cur.execute("SELECT permission_code FROM role_permissions WHERE role_id=%s ORDER BY permission_code", (role_id,))
    return [row["permission_code"] for row in cur.fetchall()]


def _role_rows(cur, roles: list[dict]) -> list[dict]:
    result = []
    for role in roles:
        result.append({"role_id": role["role_id"], "name": role["name"],
                       "description": role["description"], "is_system": role["is_system"],
                       "created_at": role["created_at"], "permission_codes": _permission_rows(cur, role["role_id"]),
                       "scopes": _scope_rows(cur, role["role_id"])})
    return result


def _validate_permissions(cur, codes: list[str], authz) -> list[str] | JSONResponse:
    normalized = list(dict.fromkeys(code.strip() for code in codes if isinstance(code, str) and code.strip()))
    if len(normalized) != len(codes):
        return _error(422, "PERMISSION_CATALOG_INVALID", "Permission codes must be non-empty strings without duplicates.")
    cur.execute("SELECT permission_code FROM permissions WHERE permission_code=ANY(%s)", (normalized,))
    found = {row["permission_code"] for row in cur.fetchall()}
    if found != set(normalized):
        return _error(422, "PERMISSION_CATALOG_INVALID", "Choose permissions from the fixed permission catalogue.")
    if "*" not in authz.permissions and not found.issubset(authz.permissions):
        return _error(403, "PERMISSION_ESCALATION", "You cannot grant a permission you do not hold.")
    return normalized


def _validate_scopes(cur, scopes: list[RoleScopeInput], authz) -> list[tuple[int | None, str | None]] | JSONResponse:
    resolved: list[tuple[int | None, str | None]] = []
    for item in scopes:
        building_id = None
        building_code = item.building_code.strip() if isinstance(item.building_code, str) else None
        system_code = item.system_type_code.strip().upper() if isinstance(item.system_type_code, str) else None
        if item.building_code is not None and not building_code:
            return _error(422, "ROLE_SCOPE_INVALID", "building_code must be a known code or null.")
        if item.system_type_code is not None and not system_code:
            return _error(422, "ROLE_SCOPE_INVALID", "system_type_code must be a known code or null.")
        if building_code:
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
            row = cur.fetchone()
            if row is None:
                return _error(422, "ROLE_SCOPE_INVALID", "The selected building does not exist.")
            building_id = row["building_id"]
        if system_code:
            cur.execute("SELECT code FROM system_types WHERE code=%s", (system_code,))
            if cur.fetchone() is None:
                return _error(422, "ROLE_SCOPE_INVALID", "The selected system type does not exist.")
        # A role manager may grant only scope already held by their own roles.
        covered = any(
            (actor_scope.building_id is None or actor_scope.building_id == building_id)
            and (actor_scope.system_type_code is None or actor_scope.system_type_code == system_code)
            and (building_id is not None or actor_scope.building_id is None)
            and (system_code is not None or actor_scope.system_type_code is None)
            for actor_scope in authz.scopes
        )
        if not covered:
            return _error(403, "ROLE_SCOPE_ESCALATION", "You cannot grant a building or system scope you do not hold.")
        resolved.append((building_id, system_code))
    if len(set(resolved)) != len(resolved):
        return _error(422, "ROLE_SCOPE_INVALID", "Duplicate role scopes are not allowed.")
    return resolved


def _role_permissions_and_scopes(cur, role_id: int, authz):
    cur.execute("SELECT personal_user_id FROM roles WHERE role_id=%s", (role_id,))
    role = cur.fetchone()
    if role is None:
        return _error(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
    if role["personal_user_id"] is not None:
        return _error(409, "PERSONAL_ROLE_ASSIGNMENT", "Personal roles are managed through the user's access endpoint.")
    codes = _permission_rows(cur, role_id)
    if "*" not in authz.permissions and not set(codes).issubset(authz.permissions):
        return _error(403, "PERMISSION_ESCALATION", "You cannot assign a role containing permissions you do not hold.")
    scopes = _scope_rows(cur, role_id)
    for scope in scopes:
        requested = RoleScopeInput(building_code=scope["building_code"], system_type_code=scope["system_type_code"])
        check = _validate_scopes(cur, [requested], authz)
        if isinstance(check, JSONResponse):
            return _error(403, "ROLE_SCOPE_ESCALATION", "You cannot assign a role containing scopes you do not hold.")
    return None


def _active_admin_count(cur) -> int:
    cur.execute("""SELECT count(DISTINCT u.user_id) AS n
                     FROM users u JOIN user_roles ur USING(user_id) JOIN roles r USING(role_id)
                    WHERE u.status='active' AND r.is_system AND r.name='Administrator'""")
    return cur.fetchone()["n"]


def _is_admin(cur, user_id: int) -> bool:
    cur.execute("""SELECT EXISTS (SELECT 1 FROM user_roles ur JOIN roles r USING(role_id)
                    WHERE ur.user_id=%s AND r.is_system AND r.name='Administrator') AS is_admin""", (user_id,))
    return bool(cur.fetchone()["is_admin"])


@router.get("/admin/permissions")
def list_permissions(request: Request):
    if _actor(request, "roles.manage") is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT permission_code,category,description,is_sensitive FROM permissions ORDER BY category,permission_code")
            rows = cur.fetchall()
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(row["category"], []).append(row)
        return {"items": rows, "count": len(rows),
                "groups": [{"category": category, "items": items}
                           for category, items in grouped.items()]}
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.get("/admin/roles")
def list_roles(request: Request):
    if _actor(request, "roles.manage") is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,description,is_system,created_at FROM roles "
                        "WHERE personal_user_id IS NULL ORDER BY lower(name),role_id")
            roles = _role_rows(cur, cur.fetchall())
            cur.execute("SELECT permission_code,category,description,is_sensitive FROM permissions ORDER BY category,permission_code")
            catalogue = cur.fetchall()
        return {"items": roles, "count": len(roles), "permission_catalogue": catalogue}
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.post("/admin/roles")
def create_role(body: RoleCreate, request: Request):
    actor = _actor(request, "roles.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
    principal, _ = actor
    name = body.name.strip()
    if not name:
        return _error(422, "ROLE_NAME_INVALID", "Role name must not be blank.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name,description,is_system,created_by) VALUES (%s,%s,false,%s) RETURNING role_id",
                        (name, body.description, principal.user_id))
            role_id = cur.fetchone()["role_id"]
            _audit(cur, principal, action="role.created", target_type="role", target_id=role_id,
                   detail={"name": name, "permission_codes": [], "scopes": []}, source_ip=request.client.host if request.client else None)
        conn.commit()
        return {"role_id": role_id, "name": name, "description": body.description,
                "is_system": False, "permission_codes": [], "scopes": []}
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.patch("/admin/roles/{role_id}")
def update_role(role_id: int, body: RoleUpdate, request: Request):
    actor = _actor(request, "roles.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
    principal, authz = actor
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return _error(422, "ROLE_UPDATE_EMPTY", "Provide at least one role field to change.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,description,is_system,created_at,personal_user_id FROM roles "
                        "WHERE role_id=%s FOR UPDATE", (role_id,))
            role = cur.fetchone()
            if role is None:
                return _error(404, "ROLE_NOT_FOUND", "The role does not exist.")
            if role.get("personal_user_id") is not None:
                return _error(409, "PERSONAL_ROLE_MANAGED_SEPARATELY",
                              "Personal roles can only be changed through the user's access endpoint.")
            if role["is_system"] and any(key != "permission_codes" for key in changes):
                return _error(409, "SYSTEM_ROLE_PROTECTED", "Only permissions can be changed on a system role.")
            audit_detail: dict[str, Any] = {"changed_fields": sorted(changes)}
            if "name" in changes:
                name = (changes["name"] or "").strip()
                if not name:
                    return _error(422, "ROLE_NAME_INVALID", "Role name must not be blank.")
                cur.execute("UPDATE roles SET name=%s WHERE role_id=%s", (name, role_id))
                audit_detail["name"] = name
            if "description" in changes:
                cur.execute("UPDATE roles SET description=%s WHERE role_id=%s", (changes["description"], role_id))
            if "permission_codes" in changes:
                codes = _validate_permissions(cur, changes["permission_codes"] or [], authz)
                if isinstance(codes, JSONResponse):
                    return codes
                if role["is_system"] and role["name"] == "Administrator" and not {
                        "users.manage", "roles.manage"}.issubset(codes):
                    return _error(409, "ADMIN_CORE_PERMISSION_REQUIRED",
                                  "The Administrator role must retain users.manage and roles.manage.")
                _set_audit_actor(cur, principal)
                # Diff in place: database triggers reject removal of either
                # Administrator safety permission, so preserving an unchanged
                # row must not be implemented as delete-and-reinsert.
                cur.execute("DELETE FROM role_permissions WHERE role_id=%s AND NOT (permission_code=ANY(%s))",
                            (role_id, codes))
                for code in codes:
                    cur.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,%s) "
                                "ON CONFLICT DO NOTHING", (role_id, code))
                audit_detail["permission_codes"] = codes
            if "scopes" in changes:
                scopes = _validate_scopes(cur, body.scopes or [], authz)
                if isinstance(scopes, JSONResponse):
                    return scopes
                _set_audit_actor(cur, principal)
                cur.execute("DELETE FROM role_scopes WHERE role_id=%s", (role_id,))
                for building_id, system_code in scopes:
                    cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,%s)",
                                (role_id, building_id, system_code))
                audit_detail["scopes"] = [scope.model_dump() for scope in (body.scopes or [])]
            _audit(cur, principal, action="role.updated", target_type="role", target_id=role_id,
                   detail=audit_detail, source_ip=request.client.host if request.client else None)
            cur.execute("SELECT role_id,name,description,is_system,created_at FROM roles WHERE role_id=%s", (role_id,))
            current = _role_rows(cur, [cur.fetchone()])[0]
        conn.commit()
        return current
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.delete("/admin/roles/{role_id}")
def delete_role(role_id: int, request: Request):
    actor = _actor(request, "roles.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage roles.")
    principal, _ = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles WHERE role_id=%s FOR UPDATE", (role_id,))
            role = cur.fetchone()
            if role is None:
                return _error(404, "ROLE_NOT_FOUND", "The role does not exist.")
            if role["personal_user_id"] is not None:
                return _error(409, "PERSONAL_ROLE_MANAGED_SEPARATELY",
                              "Personal roles are deleted automatically with their user.")
            if role["is_system"]:
                return _error(409, "SYSTEM_ROLE_PROTECTED", "System roles cannot be deleted.")
            cur.execute("SELECT EXISTS(SELECT 1 FROM user_roles WHERE role_id=%s) AS assigned", (role_id,))
            if cur.fetchone()["assigned"]:
                return _error(409, "ROLE_IN_USE", "Remove this role from users before deleting it.")
            _audit(cur, principal, action="role.deleted", target_type="role", target_id=role_id,
                   detail={"name": role["name"]}, source_ip=request.client.host if request.client else None)
            cur.execute("DELETE FROM roles WHERE role_id=%s", (role_id,))
        conn.commit()
        return {"status": "deleted", "role_id": role_id}
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def _effective_access(cur, user_id: int) -> dict[str, Any]:
    authz = rbac.load_authorization(cur, user_id)
    cur.execute("""SELECT DISTINCT b.building_code,rs.system_type_code
                     FROM user_roles ur JOIN role_scopes rs USING(role_id)
                     LEFT JOIN buildings b USING(building_id)
                    WHERE ur.user_id=%s
                    ORDER BY b.building_code NULLS FIRST,rs.system_type_code NULLS FIRST""", (user_id,))
    scopes = [{"building_code": row["building_code"], "system_type_code": row["system_type_code"]}
              for row in cur.fetchall()]
    return {"permissions": sorted(authz.permissions), "scopes": scopes}


def _access_snapshot(cur, user_id: int) -> dict[str, Any]:
    cur.execute("""SELECT r.role_id FROM user_roles ur JOIN roles r USING(role_id)
                    WHERE ur.user_id=%s AND r.personal_user_id IS NULL ORDER BY r.role_id""", (user_id,))
    role_ids = [row["role_id"] for row in cur.fetchall()]
    cur.execute("SELECT role_id FROM roles WHERE personal_user_id=%s", (user_id,))
    personal = cur.fetchone()
    permission_codes: list[str] = []
    scopes: list[dict] = []
    if personal is not None:
        permission_codes = _permission_rows(cur, personal["role_id"])
        scopes = _scope_rows(cur, personal["role_id"])
    return {"role_ids": role_ids,
            "personal": {"permission_codes": permission_codes, "scopes": scopes},
            "effective": _effective_access(cur, user_id)}


@router.get("/admin/scope-options")
def scope_options(request: Request):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
    _, authz = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT building_id,building_code,name FROM buildings ORDER BY building_code,building_id")
            buildings = [row for row in cur.fetchall()
                         if any(scope.building_id is None or scope.building_id == row["building_id"]
                                for scope in authz.scopes)]
            cur.execute("SELECT code FROM system_types ORDER BY code")
            systems = [row for row in cur.fetchall()
                       if any(scope.system_type_code is None or scope.system_type_code == row["code"]
                              for scope in authz.scopes)]
        return {"buildings": buildings, "system_types": systems}
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.get("/admin/users/{user_id}/access")
def get_user_access(user_id: int, request: Request):
    if _actor(request, "users.manage") is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM users WHERE user_id=%s", (user_id,))
            if cur.fetchone() is None:
                return _error(404, "USER_NOT_FOUND", "The user does not exist.")
            return _access_snapshot(cur, user_id)
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.put("/admin/users/{user_id}/access")
def put_user_access(user_id: int, body: UserAccessUpdate, request: Request):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage user access.")
    principal, authz = actor
    if len(set(body.role_ids)) != len(body.role_ids):
        return _error(422, "USER_ROLES_INVALID", "Role IDs must not contain duplicates.")
    if any(isinstance(role_id, bool) or not isinstance(role_id, int) or role_id < 1 for role_id in body.role_ids):
        return _error(422, "USER_ROLES_INVALID", "Role IDs must be positive integers.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,status,email FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            target = cur.fetchone()
            if target is None:
                return _error(404, "USER_NOT_FOUND", "The user does not exist.")
            cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles "
                        "WHERE role_id=ANY(%s) ORDER BY role_id", (body.role_ids,))
            roles = cur.fetchall()
            if len(roles) != len(body.role_ids):
                return _error(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
            if any(role["personal_user_id"] is not None for role in roles):
                return _error(409, "PERSONAL_ROLE_ASSIGNMENT",
                              "Personal roles are managed through the personal access field.")
            for role in roles:
                denied = _role_permissions_and_scopes(cur, role["role_id"], authz)
                if denied is not None:
                    return denied

            desired_permissions = _validate_permissions(cur, body.personal.permission_codes, authz)
            if isinstance(desired_permissions, JSONResponse):
                return desired_permissions
            desired_scopes = _validate_scopes(cur, body.personal.scopes, authz)
            if isinstance(desired_scopes, JSONResponse):
                return desired_scopes

            cur.execute("SELECT role_id FROM roles WHERE personal_user_id=%s FOR UPDATE", (user_id,))
            personal_row = cur.fetchone()
            personal_role_created = personal_row is None
            if personal_row is None:
                cur.execute("""INSERT INTO roles(name,description,is_system,created_by,personal_user_id)
                               VALUES (%s,'Per-user access checklist',false,%s,%s) RETURNING role_id""",
                            (f"Personal access {user_id}", principal.user_id, user_id))
                personal_role_id = cur.fetchone()["role_id"]
            else:
                personal_role_id = personal_row["role_id"]
            cur.execute("SELECT role_id FROM user_roles WHERE user_id=%s AND role_id=%s",
                        (user_id, personal_role_id))
            personal_assigned = cur.fetchone() is not None

            before = _access_snapshot(cur, user_id)
            current_role_ids = set(before["role_ids"])
            wanted_role_ids = set(body.role_ids)
            if target["status"] == "active" and _is_admin(cur, user_id) and \
                    not any(role["is_system"] and role["name"] == "Administrator" for role in roles) and \
                    _active_admin_count(cur) <= 1:
                return _error(409, "LAST_ADMINISTRATOR", "The last active Administrator role cannot be removed.")

            _set_audit_actor(cur, principal)
            if current_role_ids != wanted_role_ids:
                cur.execute("DELETE FROM user_roles ur USING roles r WHERE ur.role_id=r.role_id "
                            "AND ur.user_id=%s AND r.personal_user_id IS NULL", (user_id,))
                for role_id in sorted(wanted_role_ids):
                    cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s)",
                                (user_id, role_id, principal.user_id))
            if not personal_assigned:
                cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s)",
                            (user_id, personal_role_id, principal.user_id))

            current_permissions = set(_permission_rows(cur, personal_role_id))
            wanted_permissions = set(desired_permissions)
            if current_permissions != wanted_permissions:
                cur.execute("DELETE FROM role_permissions WHERE role_id=%s", (personal_role_id,))
                for code in sorted(wanted_permissions):
                    cur.execute("INSERT INTO role_permissions(role_id,permission_code) VALUES (%s,%s)",
                                (personal_role_id, code))
            cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s", (personal_role_id,))
            current_scope_ids = {(row["building_id"], row["system_type_code"]) for row in cur.fetchall()}
            wanted_scope_ids = set(desired_scopes)
            if current_scope_ids != wanted_scope_ids:
                cur.execute("DELETE FROM role_scopes WHERE role_id=%s", (personal_role_id,))
                for building_id, system_code in sorted(wanted_scope_ids,
                                                       key=lambda item: (item[0] or -1, item[1] or "")):
                    cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,%s)",
                                (personal_role_id, building_id, system_code))

            after = _access_snapshot(cur, user_id)
            if personal_role_created or before != after:
                _audit(cur, principal, action="user.access_updated", target_type="user", target_id=user_id,
                       detail={"before": before, "after": after},
                       source_ip=request.client.host if request.client else None)
        conn.commit()
        return after
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def _user_summary(cur, row: dict, *, actor_id: int, active_admin_count: int) -> dict:
    cur.execute("""SELECT r.role_id,r.name FROM user_roles ur JOIN roles r USING(role_id)
                    WHERE ur.user_id=%s AND r.personal_user_id IS NULL ORDER BY lower(r.name)""", (row["user_id"],))
    roles = cur.fetchall()
    is_self = actor_id == row["user_id"]
    is_active_last_admin = (row["status"] == "active" and row["is_administrator"]
                            and active_admin_count <= 1)
    return {"user_id": row["user_id"], "email": row["email"], "display_name": row["display_name"],
            "status": row["status"], "expires_at": row["expires_at"], "created_at": row["created_at"],
            "last_login_at": row["last_login_at"], "roles": roles,
            "can_disable": not is_self and row["status"] != "disabled" and not is_active_last_admin,
            "can_delete": not is_self and row["status"] in {"disabled", "pending"},
            "disabled_at": row["disabled_at"] if row["status"] == "disabled" else None}


_USER_SELECT = """SELECT u.user_id,u.email,u.display_name,u.status,u.expires_at,u.created_at,u.last_login_at,
                          EXISTS (SELECT 1 FROM user_roles ur JOIN roles r USING(role_id)
                                   WHERE ur.user_id=u.user_id AND r.is_system AND r.name='Administrator')
                              AS is_administrator,
                          CASE WHEN u.status='disabled' THEN
                              (SELECT al.occurred_at FROM audit_log al
                                WHERE al.target_type='user' AND al.target_id=u.user_id::TEXT
                                  AND al.action='user.disabled'
                                ORDER BY al.occurred_at DESC,al.audit_id DESC LIMIT 1)
                              ELSE NULL END AS disabled_at
                     FROM users u"""


@router.get("/admin/users")
def list_users(request: Request, q: str | None = None, status: str | None = None,
               limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, _ = actor
    if status is not None and status not in {"pending", "active", "disabled"}:
        return _error(422, "USER_STATUS_INVALID", "Choose pending, active, or disabled.")
    where, params = ["TRUE"], []
    if q:
        where.append("(u.email ILIKE %s OR u.display_name ILIKE %s)")
        params.extend([f"%{q}%", f"%{q}%"])
    if status:
        where.append("u.status=%s")
        params.append(status)
    condition = " AND ".join(where)
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            active_admin_count = _active_admin_count(cur)
            cur.execute(f"SELECT count(*) AS n FROM users u WHERE {condition}", tuple(params))
            total = cur.fetchone()["n"]
            cur.execute(f"""{_USER_SELECT} WHERE {condition}
                               ORDER BY lower(u.email),u.user_id LIMIT %s OFFSET %s""",
                        tuple(params + [limit, offset]))
            items = [_user_summary(cur, row, actor_id=principal.user_id,
                                   active_admin_count=active_admin_count) for row in cur.fetchall()]
        return {"items": items, "total": total, "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None}
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.get("/admin/users/{user_id}")
def get_user(user_id: int, request: Request):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, _ = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            active_admin_count = _active_admin_count(cur)
            cur.execute(f"""{_USER_SELECT} WHERE u.user_id=%s""", (user_id,))
            row = cur.fetchone()
            if row is None:
                return _error(404, "USER_NOT_FOUND", "The user does not exist.")
            return _user_summary(cur, row, actor_id=principal.user_id,
                                 active_admin_count=active_admin_count)
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.patch("/admin/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, authz = actor
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return _error(422, "USER_UPDATE_EMPTY", "Provide at least one user field to change.")
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute(_LAST_ADMIN_LOCK)
            cur.execute("""SELECT user_id,email,display_name,status,expires_at,created_at,last_login_at
                             FROM users WHERE user_id=%s FOR UPDATE""", (user_id,))
            user = cur.fetchone()
            if user is None:
                return _error(404, "USER_NOT_FOUND", "The user does not exist.")
            if not rbac.target_within_actor(cur, user_id, authz):
                return _error(403, "USER_TARGET_PRIVILEGED",
                              "You cannot manage an account with permissions or scopes you do not hold.")
            if "email" in changes:
                email = (changes["email"] or "").strip().lower()
                if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
                    return _error(422, "USER_EMAIL_INVALID", "Provide a valid email address.")
                changes["email"] = email
            if "display_name" in changes:
                display = (changes["display_name"] or "").strip()
                if not display:
                    return _error(422, "USER_DISPLAY_NAME_INVALID", "Display name must not be blank.")
                changes["display_name"] = display
            if "status" in changes and changes["status"] not in {"pending", "active", "disabled"}:
                return _error(422, "USER_STATUS_INVALID", "Choose pending, active, or disabled.")
            if changes.get("status") == "disabled" and principal.user_id == user_id:
                return _error(409, "CANNOT_MODIFY_SELF", "You cannot disable your own account.")
            requested_role_ids = None
            role_names = None
            access_before = _access_snapshot(cur, user_id) if "role_ids" in changes else None
            if "role_ids" in changes:
                requested_role_ids = list(dict.fromkeys(changes.pop("role_ids") or []))
                if any(isinstance(role_id, bool) or not isinstance(role_id, int) or role_id < 1
                       for role_id in requested_role_ids):
                    return _error(422, "USER_ROLES_INVALID", "Role IDs must be positive integers.")
                cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles "
                            "WHERE role_id=ANY(%s) ORDER BY role_id", (requested_role_ids,))
                roles = cur.fetchall()
                if len(roles) != len(requested_role_ids):
                    return _error(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
                for role in roles:
                    if role["personal_user_id"] is not None:
                        return _error(409, "PERSONAL_ROLE_ASSIGNMENT",
                                      "Personal roles are managed through the user's access endpoint.")
                    denied = _role_permissions_and_scopes(cur, role["role_id"], authz)
                    if denied is not None:
                        return denied
                role_names = [row["name"] for row in roles]
            new_status = changes.get("status", user["status"])
            currently_admin = _is_admin(cur, user_id)
            if user["status"] == "active" and currently_admin and new_status != "active" and _active_admin_count(cur) <= 1:
                return _error(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be disabled or set pending.")
            if requested_role_ids is not None and user["status"] == "active" and currently_admin:
                administrator_role = next((r["role_id"] for r in roles if r["is_system"] and r["name"] == "Administrator"), None)
                if administrator_role is None and _active_admin_count(cur) <= 1:
                    return _error(409, "LAST_ADMINISTRATOR", "The last active Administrator role cannot be removed.")

            before = {key: user[key] for key in changes}
            if changes:
                assignments = ",".join(f"{field}=%s" for field in changes)
                cur.execute(f"UPDATE users SET {assignments} WHERE user_id=%s", tuple(changes.values()) + (user_id,))
            if requested_role_ids is not None:
                cur.execute("DELETE FROM user_roles WHERE user_id=%s", (user_id,))
                for role_id in requested_role_ids:
                    cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s)",
                                (user_id, role_id, principal.user_id))
            sessions_revoked = 0
            tokens_revoked = 0
            if new_status == "disabled":
                sessions_revoked = auth_service.revoke_user_sessions(cur, user_id)
                cur.execute("""UPDATE account_tokens SET revoked_at=now()
                                 WHERE user_id=%s AND used_at IS NULL AND revoked_at IS NULL
                                 RETURNING account_token_id""", (user_id,))
                tokens_revoked = len(cur.fetchall())
            action = "user.disabled" if user["status"] != "disabled" and new_status == "disabled" else (
                "user.enabled" if user["status"] != "active" and new_status == "active" else "user.updated")
            detail = {"changed_fields": sorted(set(changes) | ({"role_ids"} if requested_role_ids is not None else set())),
                      "before": before, "after": changes, "sessions_revoked": sessions_revoked,
                      "account_tokens_revoked": tokens_revoked}
            if role_names is not None:
                detail["role_names"] = role_names
                detail["access_before"] = access_before
                detail["access_after"] = _access_snapshot(cur, user_id)
            _audit(cur, principal, action=action, target_type="user", target_id=user_id,
                   detail=detail, source_ip=request.client.host if request.client else None)
            active_admin_count = _active_admin_count(cur)
            cur.execute(f"""{_USER_SELECT} WHERE u.user_id=%s""", (user_id,))
            updated = _user_summary(cur, cur.fetchone(), actor_id=principal.user_id,
                                    active_admin_count=active_admin_count)
        conn.commit()
        return updated
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.post("/admin/users/{user_id}/disable")
def disable_user(user_id: int, request: Request):
    """Reversible, idempotent access removal; PATCH remains the canonical implementation."""
    return update_user(user_id, UserUpdate(status="disabled"), request)


@router.post("/admin/users/{user_id}/enable")
def enable_user(user_id: int, request: Request):
    """Restore the user's unchanged roles and scopes by setting status back to active."""
    return update_user(user_id, UserUpdate(status="active"), request)


@router.delete("/admin/users/{user_id}")
def delete_user(user_id: int, request: Request, body: DeleteUserConfirmation | None = None):
    actor = _actor(request, "users.manage")
    if actor is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot manage users.")
    principal, _ = actor
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute(_LAST_ADMIN_LOCK)
            cur.execute("SELECT user_id,email,display_name,status FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            user = cur.fetchone()
            if user is None:
                return _error(404, "USER_NOT_FOUND", "The user does not exist.")
            if principal.user_id == user_id:
                return _error(409, "CANNOT_MODIFY_SELF", "You cannot permanently delete your own account.")
            provided_email = body.confirm_email if body is not None else None
            if (not isinstance(provided_email, str) or not provided_email.strip()
                    or provided_email.strip().casefold() != user["email"].strip().casefold()):
                return _error(422, "DELETE_CONFIRMATION_REQUIRED",
                              "Provide the user's exact email in confirm_email to permanently delete this account.")
            if user["status"] == "active" and _is_admin(cur, user_id) and _active_admin_count(cur) <= 1:
                return _error(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be deleted.")
            if user["status"] == "active":
                return _error(409, "USER_MUST_BE_DISABLED_FIRST",
                              "Disable the user first; permanent deletion is available only for disabled or pending accounts.")

            cur.execute("""SELECT r.role_id,r.name,r.personal_user_id FROM user_roles ur
                             JOIN roles r USING(role_id) WHERE ur.user_id=%s ORDER BY r.role_id""", (user_id,))
            assigned_roles = cur.fetchall()
            cur.execute("SELECT role_id,name FROM roles WHERE personal_user_id=%s ORDER BY role_id", (user_id,))
            personal_roles = cur.fetchall()
            personal_role_ids = [role["role_id"] for role in personal_roles]
            cur.execute("SELECT count(*) AS n FROM user_sessions WHERE user_id=%s", (user_id,))
            sessions_removed = cur.fetchone()["n"]
            cur.execute("SELECT count(*) AS n FROM account_tokens WHERE user_id=%s", (user_id,))
            tokens_removed = cur.fetchone()["n"]
            cur.execute("""SELECT count(*) AS n FROM dashboard_layouts
                             WHERE user_id=%s OR role_id=ANY(%s)""", (user_id, personal_role_ids))
            layouts_removed = cur.fetchone()["n"]
            cur.execute("SELECT count(*) AS n FROM user_roles WHERE user_id=%s", (user_id,))
            assignments_removed = cur.fetchone()["n"]
            if personal_role_ids:
                cur.execute("SELECT count(*) AS n FROM role_permissions WHERE role_id=ANY(%s)",
                            (personal_role_ids,))
                personal_permissions_removed = cur.fetchone()["n"]
                cur.execute("SELECT count(*) AS n FROM role_scopes WHERE role_id=ANY(%s)",
                            (personal_role_ids,))
                personal_scopes_removed = cur.fetchone()["n"]
            else:
                personal_permissions_removed = personal_scopes_removed = 0
            removed = {
                "sessions": sessions_removed,
                "tokens": tokens_removed,
                "layouts": layouts_removed,
                "role_assignments": assignments_removed,
                "personal_access": {"roles": len(personal_roles),
                                    "permissions": personal_permissions_removed,
                                    "scopes": personal_scopes_removed},
            }
            role_names = sorted({role["name"] for role in assigned_roles + personal_roles})
            _audit(cur, principal, action="user.deleted", target_type="user", target_id=user_id,
                   detail={"email": user["email"], "display_name": user["display_name"],
                           "previous_status": user["status"], "role_names": role_names,
                           "removed": removed},
                   source_ip=request.client.host if request.client else None)
            cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
        conn.commit()
        return {"status": "deleted", "user_id": user_id, "removed": removed}
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()


@router.get("/admin/audit")
def list_audit(request: Request, action: str | None = None, actor_user_id: int | None = None,
               target_type: str | None = None, target_id: str | None = None,
               occurred_after: datetime | None = None, occurred_before: datetime | None = None,
               limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    if _actor(request, "audit.view") is None:
        return _error(403, "AUTH_FORBIDDEN", "This account cannot view the audit log.")
    if occurred_after and occurred_before and occurred_after > occurred_before:
        return _error(422, "AUDIT_FILTER_INVALID", "occurred_after must not be later than occurred_before.")
    clauses, params = ["TRUE"], []
    for column, value in (("action", action), ("actor_user_id", actor_user_id),
                          ("target_type", target_type), ("target_id", target_id)):
        if value is not None:
            clauses.append(f"{column}=%s")
            params.append(value)
    if occurred_after is not None:
        clauses.append("occurred_at >= %s")
        params.append(occurred_after)
    if occurred_before is not None:
        clauses.append("occurred_at <= %s")
        params.append(occurred_before)
    where = " AND ".join(clauses)
    conn = None
    try:
        conn = default_connection()
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) AS n FROM audit_log WHERE {where}", tuple(params))
            total = cur.fetchone()["n"]
            cur.execute(f"""SELECT audit_id,occurred_at,actor_user_id,actor_email,action,target_type,target_id,detail,source_ip
                               FROM audit_log WHERE {where} ORDER BY occurred_at DESC,audit_id DESC LIMIT %s OFFSET %s""",
                        tuple(params + [limit, offset]))
            items = cur.fetchall()
        return {"items": items, "total": total, "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None}
    except Exception as exc:
        return _failure(exc)
    finally:
        if conn is not None:
            conn.close()
