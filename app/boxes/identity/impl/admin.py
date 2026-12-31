"""Administrative role, user and audit operations of the Identity box (private). Moved, not redesigned (step 22d), from the handlers
of ``app/api/admin_api.py`` (Ahmed's code): the SQL, the audit inserts, the commit points and every safety rule are unchanged.
What differs: each function takes the connection factory (``connect``) and the caller (principal / authorization, resolved at the HTTP
edge) as arguments, and the places that answered ``_error(status, code, message)`` now raise ``IdentityRefusal`` with the same
status, code and message (the edge turns it into the same JSON). A database outage is the same 503 ``ADMIN_DATABASE_UNAVAILABLE``.
Role scopes arrive as plain dicts ``{"building_code", "system_type_code"}`` instead of the request model."""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.boxes.identity.errors import AuthBackendUnavailable, IdentityRefusal
from app.boxes.identity.impl import auth_service, rbac
from app.boxes.identity.impl.security import db_error_types

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LAST_ADMIN_LOCK = "SELECT pg_advisory_xact_lock(hashtext('anzma_last_administrator_guard'))"


def _refuse(status: int, code: str, message: str) -> IdentityRefusal:
    return IdentityRefusal(status, code, message)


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
    """The refusal for a known database failure; any other exception is raised again unchanged."""
    if isinstance(exc, AuthBackendUnavailable) or isinstance(exc, db_error_types()):
        return _refuse(503, "ADMIN_DATABASE_UNAVAILABLE", "The administration database is unavailable.")
    state = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    if state == "23505":
        return _refuse(409, "ADMIN_CONFLICT", "The requested value conflicts with an existing record.")
    if state == "23000" and "last active administrator" in str(exc).lower():
        return _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be disabled or deleted.")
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




def _validate_permissions(cur, codes: list[str], authz) -> list[str]:
    normalized = list(dict.fromkeys(code.strip() for code in codes if isinstance(code, str) and code.strip()))
    if len(normalized) != len(codes):
        raise _refuse(422, "PERMISSION_CATALOG_INVALID", "Permission codes must be non-empty strings without duplicates.")
    cur.execute("SELECT permission_code FROM permissions WHERE permission_code=ANY(%s)", (normalized,))
    found = {row["permission_code"] for row in cur.fetchall()}
    if found != set(normalized):
        raise _refuse(422, "PERMISSION_CATALOG_INVALID", "Choose permissions from the fixed permission catalogue.")
    if "*" not in authz.permissions and not found.issubset(authz.permissions):
        raise _refuse(403, "PERMISSION_ESCALATION", "You cannot grant a permission you do not hold.")
    return normalized


def _validate_scopes(cur, scopes: list[dict], authz) -> list[tuple[int | None, str | None]]:
    resolved: list[tuple[int | None, str | None]] = []
    for item in scopes:
        building_id = None
        building_code = item["building_code"].strip() if isinstance(item["building_code"], str) else None
        system_code = item["system_type_code"].strip().upper() if isinstance(item["system_type_code"], str) else None
        if item["building_code"] is not None and not building_code:
            raise _refuse(422, "ROLE_SCOPE_INVALID", "building_code must be a known code or null.")
        if item["system_type_code"] is not None and not system_code:
            raise _refuse(422, "ROLE_SCOPE_INVALID", "system_type_code must be a known code or null.")
        if building_code:
            cur.execute("SELECT building_id FROM buildings WHERE building_code=%s", (building_code,))
            row = cur.fetchone()
            if row is None:
                raise _refuse(422, "ROLE_SCOPE_INVALID", "The selected building does not exist.")
            building_id = row["building_id"]
        if system_code:
            cur.execute("SELECT code FROM system_types WHERE code=%s", (system_code,))
            if cur.fetchone() is None:
                raise _refuse(422, "ROLE_SCOPE_INVALID", "The selected system type does not exist.")
        # A role manager may grant only scope already held by their own roles.
        covered = any(
            (actor_scope.building_id is None or actor_scope.building_id == building_id)
            and (actor_scope.system_type_code is None or actor_scope.system_type_code == system_code)
            and (building_id is not None or actor_scope.building_id is None)
            and (system_code is not None or actor_scope.system_type_code is None)
            for actor_scope in authz.scopes
        )
        if not covered:
            raise _refuse(403, "ROLE_SCOPE_ESCALATION", "You cannot grant a building or system scope you do not hold.")
        resolved.append((building_id, system_code))
    if len(set(resolved)) != len(resolved):
        raise _refuse(422, "ROLE_SCOPE_INVALID", "Duplicate role scopes are not allowed.")
    return resolved


def _role_permissions_and_scopes(cur, role_id: int, authz):
    cur.execute("SELECT personal_user_id FROM roles WHERE role_id=%s", (role_id,))
    role = cur.fetchone()
    if role is None:
        raise _refuse(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
    if role["personal_user_id"] is not None:
        raise _refuse(409, "PERSONAL_ROLE_ASSIGNMENT", "Personal roles are managed through the user's access endpoint.")
    codes = _permission_rows(cur, role_id)
    if "*" not in authz.permissions and not set(codes).issubset(authz.permissions):
        raise _refuse(403, "PERMISSION_ESCALATION", "You cannot assign a role containing permissions you do not hold.")
    scopes = _scope_rows(cur, role_id)
    for scope in scopes:
        requested = {"building_code": scope["building_code"], "system_type_code": scope["system_type_code"]}
        try:
            _validate_scopes(cur, [requested], authz)
        except IdentityRefusal:
            raise _refuse(403, "ROLE_SCOPE_ESCALATION", "You cannot assign a role containing scopes you do not hold.")
    cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s", (role_id,))
    _require_pairs(authz, codes, [(row["building_id"], row["system_type_code"]) for row in cur.fetchall()])


def _require_pairs(authz, codes: list[str], scope_ids: list[tuple[int | None, str | None]]) -> None:
    if not rbac.holds_pairs(authz, [(code, *scope) for code in codes for scope in scope_ids]):
        raise _refuse(403, "ROLE_SCOPE_ESCALATION",
                      "You cannot grant a permission in a building or system where you do not hold it.")


def _active_admin_count(cur) -> int:
    cur.execute("""SELECT count(DISTINCT u.user_id) AS n
                     FROM users u JOIN user_roles ur USING(user_id) JOIN roles r USING(role_id)
                    WHERE u.status='active' AND NOT u.is_vendor AND r.is_system AND r.name='Administrator'""")
    return cur.fetchone()["n"]


def _is_admin(cur, user_id: int) -> bool:
    """One of the client's own administrators (the last-administrator guard): Anzma accounts do not count."""
    cur.execute("""SELECT EXISTS (SELECT 1 FROM user_roles ur JOIN users u USING(user_id) JOIN roles r USING(role_id)
                    WHERE ur.user_id=%s AND NOT u.is_vendor AND r.is_system AND r.name='Administrator') AS is_admin""",
                (user_id,))
    return bool(cur.fetchone()["is_admin"])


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


def _user_summary(cur, row: dict, *, actor_id: int, active_admin_count: int) -> dict:
    cur.execute("""SELECT r.role_id,r.name FROM user_roles ur JOIN roles r USING(role_id)
                    WHERE ur.user_id=%s AND r.personal_user_id IS NULL ORDER BY lower(r.name)""", (row["user_id"],))
    roles = cur.fetchall()
    cur.execute("""SELECT count(*) AS owned,
                          count(*) FILTER (WHERE EXISTS (SELECT 1 FROM dashboard_grants g WHERE g.dashboard_id=d.dashboard_id)) AS shared
                     FROM dashboards d WHERE d.owner_user_id=%s""", (row["user_id"],))
    dashboards = cur.fetchone()
    is_self = actor_id == row["user_id"]
    manageable = not rbac.vendor_protected(cur, actor_id, row["user_id"])
    is_active_last_admin = (row["status"] == "active" and row["is_administrator"]
                            and active_admin_count <= 1)
    return {"user_id": row["user_id"], "email": row["email"], "display_name": row["display_name"],
            "status": row["status"], "expires_at": row["expires_at"], "created_at": row["created_at"],
            "last_login_at": row["last_login_at"], "roles": roles,
            "can_disable": manageable and not is_self and row["status"] != "disabled" and not is_active_last_admin,
            "can_delete": manageable and not is_self and row["status"] in {"disabled", "pending"},
            # Deleting the account deletes these dashboards (and every share of them): shown to the administrator first.
            "dashboards_owned": dashboards["owned"], "dashboards_shared": dashboards["shared"],
            "disabled_at": row["disabled_at"] if row["status"] == "disabled" else None}


_USER_SELECT = """SELECT u.user_id,u.email,u.display_name,u.status,u.expires_at,u.created_at,u.last_login_at,
                          EXISTS (SELECT 1 FROM user_roles ur JOIN roles r USING(role_id)
                                   WHERE ur.user_id=u.user_id AND r.is_system AND r.name='Administrator')
                              AND NOT u.is_vendor AS is_administrator,
                          CASE WHEN u.status='disabled' THEN
                              (SELECT al.occurred_at FROM audit_log al
                                WHERE al.target_type='user' AND al.target_id=u.user_id::TEXT
                                  AND al.action='user.disabled'
                                ORDER BY al.occurred_at DESC,al.audit_id DESC LIMIT 1)
                              ELSE NULL END AS disabled_at
                     FROM users u"""


def require_assignable_role(cur, actor, role_id: int):
    """Whether the actor may hand out this role at all; returns the actor narrowed to their users.manage scopes."""
    if not actor.allows("users.manage"):
        raise _refuse(403, "AUTH_FORBIDDEN", "Giving or removing a role needs the permission to manage users.")
    scoped = actor.for_permissions(["users.manage"])
    _role_permissions_and_scopes(cur, role_id, scoped)
    return scoped


def lock_administrators(cur) -> None:
    """Taken before any account row lock, the order the user screens use."""
    cur.execute(_LAST_ADMIN_LOCK)


def _guard_role_change(cur, actor, user_id: int, role_id: int):
    """The checks of a role assignment through the user screens, for one role on the caller's own transaction."""
    scoped = require_assignable_role(cur, actor, role_id)
    cur.execute("SELECT user_id FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
    if cur.fetchone() is None:
        raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
    if not rbac.target_within_actor(cur, user_id, scoped):
        raise _refuse(403, "USER_TARGET_PRIVILEGED", "You cannot manage an account with permissions or scopes you do not hold.")


def record_audit(cur, actor, *, action: str, target_type: str, target_id: int | str, detail: dict[str, Any],
                 source_ip: str | None) -> None:
    _audit(cur, actor, action=action, target_type=target_type, target_id=target_id, detail=detail, source_ip=source_ip)


def grant_role(cur, actor, user_id: int, role_id: int, *, team_id: int | None = None, source_ip: str | None = None) -> bool:
    """True when this call gave the role, False when the user already had it."""
    _guard_role_change(cur, actor, user_id, role_id)
    _set_audit_actor(cur, actor)
    cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s) "
                "ON CONFLICT DO NOTHING RETURNING user_id", (user_id, role_id, actor.user_id))
    if cur.fetchone() is None:
        return False
    _audit(cur, actor, action="user.role_granted", target_type="user", target_id=user_id,
           detail={"role_id": role_id, "team_id": team_id}, source_ip=source_ip)
    return True


def revoke_role(cur, actor, user_id: int, role_id: int, *, team_id: int | None = None, source_ip: str | None = None) -> None:
    cur.execute(_LAST_ADMIN_LOCK)
    _guard_role_change(cur, actor, user_id, role_id)
    cur.execute("SELECT name,personal_user_id FROM roles WHERE role_id=%s", (role_id,))
    if cur.fetchone()["name"] == "Administrator" and _is_admin(cur, user_id) and _active_admin_count(cur) <= 1:
        raise _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator role cannot be removed.")
    _set_audit_actor(cur, actor)
    cur.execute("DELETE FROM user_roles WHERE user_id=%s AND role_id=%s RETURNING user_id", (user_id, role_id))
    if cur.fetchone() is not None:
        _audit(cur, actor, action="user.role_revoked", target_type="user", target_id=user_id,
               detail={"role_id": role_id, "team_id": team_id}, source_ip=source_ip)


def role_access(cur, role_id: int):
    """What one assignable role allows, as an Authorization without a user; None = unknown or personal role."""
    cur.execute("SELECT name,personal_user_id FROM roles WHERE role_id=%s", (role_id,))
    role = cur.fetchone()
    if role is None or role["personal_user_id"] is not None:
        return None
    permissions = frozenset(_permission_rows(cur, role_id))
    cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s", (role_id,))
    scopes = tuple(rbac.Scope(row["building_id"], row["system_type_code"]) for row in cur.fetchall())
    return rbac.Authorization(0, "", permissions, scopes, (role["name"],))


def role_names(cur) -> list[dict]:
    cur.execute("SELECT role_id,name FROM roles WHERE personal_user_id IS NULL ORDER BY lower(name),role_id")
    return [{"role_id": row["role_id"], "name": row["name"]} for row in cur.fetchall()]


def list_permissions(connect) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT permission_code,category,description,is_sensitive FROM permissions ORDER BY category,permission_code")
            rows = cur.fetchall()
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(row["category"], []).append(row)
        return {"items": rows, "count": len(rows),
                "groups": [{"category": category, "items": items}
                           for category, items in grouped.items()]}
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def list_roles(connect) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,description,is_system,created_at FROM roles "
                        "WHERE personal_user_id IS NULL ORDER BY lower(name),role_id")
            roles = _role_rows(cur, cur.fetchall())
            cur.execute("SELECT permission_code,category,description,is_sensitive FROM permissions ORDER BY category,permission_code")
            catalogue = cur.fetchall()
        return {"items": roles, "count": len(roles), "permission_catalogue": catalogue}
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def create_role(connect, principal, name: str, description: str | None, source_ip: str | None) -> dict:
    name = name.strip()
    if not name:
        raise _refuse(422, "ROLE_NAME_INVALID", "Role name must not be blank.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name,description,is_system,created_by) VALUES (%s,%s,false,%s) RETURNING role_id",
                        (name, description, principal.user_id))
            role_id = cur.fetchone()["role_id"]
            _audit(cur, principal, action="role.created", target_type="role", target_id=role_id,
                   detail={"name": name, "permission_codes": [], "scopes": []}, source_ip=source_ip)
        conn.commit()
        return {"role_id": role_id, "name": name, "description": description,
                "is_system": False, "permission_codes": [], "scopes": []}
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def update_role(connect, principal, authz, role_id: int, changes: dict, scopes: list[dict], source_ip: str | None) -> dict:
    scopes_input = scopes or []
    if not changes:
        raise _refuse(422, "ROLE_UPDATE_EMPTY", "Provide at least one role field to change.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,description,is_system,created_at,personal_user_id FROM roles "
                        "WHERE role_id=%s FOR UPDATE", (role_id,))
            role = cur.fetchone()
            if role is None:
                raise _refuse(404, "ROLE_NOT_FOUND", "The role does not exist.")
            if role.get("personal_user_id") is not None:
                raise _refuse(409, "PERSONAL_ROLE_MANAGED_SEPARATELY",
                              "Personal roles can only be changed through the user's access endpoint.")
            if role["is_system"] and any(key != "permission_codes" for key in changes):
                raise _refuse(409, "SYSTEM_ROLE_PROTECTED", "Only permissions can be changed on a system role.")
            audit_detail: dict[str, Any] = {"changed_fields": sorted(changes)}
            if "permission_codes" in changes or "scopes" in changes:
                # The role as it is now must be within reach too, or a limited manager could empty or narrow it.
                cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s", (role_id,))
                held = [(row["building_id"], row["system_type_code"]) for row in cur.fetchall()]
                _require_pairs(authz, _permission_rows(cur, role_id), held)
            if "name" in changes:
                name = (changes["name"] or "").strip()
                if not name:
                    raise _refuse(422, "ROLE_NAME_INVALID", "Role name must not be blank.")
                cur.execute("UPDATE roles SET name=%s WHERE role_id=%s", (name, role_id))
                audit_detail["name"] = name
            if "description" in changes:
                cur.execute("UPDATE roles SET description=%s WHERE role_id=%s", (changes["description"], role_id))
            if "permission_codes" in changes:
                codes = _validate_permissions(cur, changes["permission_codes"] or [], authz)
                if role["is_system"] and role["name"] == "Administrator" and not {
                        "users.manage", "roles.manage"}.issubset(codes):
                    raise _refuse(409, "ADMIN_CORE_PERMISSION_REQUIRED",
                                  "The Administrator role must retain users.manage and roles.manage.")
                # Anzma accounts hold this role, so taking a permission out of it acts on them.
                if role["is_system"] and role["name"] == "Administrator" and set(_permission_rows(cur, role_id)) - set(codes) \
                        and rbac.vendor_protected(cur, principal.user_id):
                    raise _refuse(409, "SYSTEM_ROLE_PROTECTED",
                                  "Permissions cannot be removed from this role: Anzma support accounts hold it.")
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
                scopes = _validate_scopes(cur, scopes or [], authz)
                _set_audit_actor(cur, principal)
                cur.execute("DELETE FROM role_scopes WHERE role_id=%s", (role_id,))
                for building_id, system_code in scopes:
                    cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,%s,%s)",
                                (role_id, building_id, system_code))
                audit_detail["scopes"] = list(scopes_input)
            if "permission_codes" in changes or "scopes" in changes:
                # The role as it would now be: every permission must be held in every scope. Refusing here commits nothing.
                cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s", (role_id,))
                held = [(row["building_id"], row["system_type_code"]) for row in cur.fetchall()]
                _require_pairs(authz, _permission_rows(cur, role_id), held)
            _audit(cur, principal, action="role.updated", target_type="role", target_id=role_id,
                   detail=audit_detail, source_ip=source_ip)
            cur.execute("SELECT role_id,name,description,is_system,created_at FROM roles WHERE role_id=%s", (role_id,))
            current = _role_rows(cur, [cur.fetchone()])[0]
        conn.commit()
        return current
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def delete_role(connect, principal, role_id: int, source_ip: str | None) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles WHERE role_id=%s FOR UPDATE", (role_id,))
            role = cur.fetchone()
            if role is None:
                raise _refuse(404, "ROLE_NOT_FOUND", "The role does not exist.")
            if role["personal_user_id"] is not None:
                raise _refuse(409, "PERSONAL_ROLE_MANAGED_SEPARATELY",
                              "Personal roles are deleted automatically with their user.")
            if role["is_system"]:
                raise _refuse(409, "SYSTEM_ROLE_PROTECTED", "System roles cannot be deleted.")
            cur.execute("SELECT EXISTS(SELECT 1 FROM user_roles WHERE role_id=%s) AS assigned", (role_id,))
            if cur.fetchone()["assigned"]:
                raise _refuse(409, "ROLE_IN_USE", "Remove this role from users before deleting it.")
            _audit(cur, principal, action="role.deleted", target_type="role", target_id=role_id,
                   detail={"name": role["name"]}, source_ip=source_ip)
            cur.execute("DELETE FROM roles WHERE role_id=%s", (role_id,))
        conn.commit()
        return {"status": "deleted", "role_id": role_id}
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        # A ticket team's authority keeps the role (teams.role_id, migration 036).
        if (getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)) == "23503":
            raise _refuse(409, "ROLE_IN_USE", "A team uses this role. Choose another role for the team first.")
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def scope_choices(cur, authz) -> dict:
    """The buildings and system types the caller's own scopes allow."""
    cur.execute("SELECT building_id,building_code,name FROM buildings ORDER BY building_code,building_id")
    buildings = [row for row in cur.fetchall()
                 if any(scope.building_id is None or scope.building_id == row["building_id"]
                        for scope in authz.scopes)]
    cur.execute("SELECT code FROM system_types ORDER BY code")
    systems = [row for row in cur.fetchall()
               if any(scope.system_type_code is None or scope.system_type_code == row["code"]
                      for scope in authz.scopes)]
    return {"buildings": buildings, "system_types": systems}


def scope_options(connect, authz) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            return scope_choices(cur, authz)
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def get_user_access(connect, user_id: int) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM users WHERE user_id=%s", (user_id,))
            if cur.fetchone() is None:
                raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
            return _access_snapshot(cur, user_id)
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def put_user_access(connect, principal, authz, user_id: int, role_ids: list[int], permission_codes: list[str], scopes: list[dict],
                    source_ip: str | None) -> dict:
    if len(set(role_ids)) != len(role_ids):
        raise _refuse(422, "USER_ROLES_INVALID", "Role IDs must not contain duplicates.")
    if any(isinstance(role_id, bool) or not isinstance(role_id, int) or role_id < 1 for role_id in role_ids):
        raise _refuse(422, "USER_ROLES_INVALID", "Role IDs must be positive integers.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute(_LAST_ADMIN_LOCK)   # two demotions at once must not remove both client administrators
            cur.execute("SELECT user_id,status,email FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            target = cur.fetchone()
            if target is None:
                raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
            if not rbac.target_within_actor(cur, user_id, authz):
                raise _refuse(403, "USER_TARGET_PRIVILEGED",
                              "You cannot manage an account with permissions or scopes you do not hold.")
            cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles "
                        "WHERE role_id=ANY(%s) ORDER BY role_id", (role_ids,))
            roles = cur.fetchall()
            if len(roles) != len(role_ids):
                raise _refuse(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
            if any(role["personal_user_id"] is not None for role in roles):
                raise _refuse(409, "PERSONAL_ROLE_ASSIGNMENT",
                              "Personal roles are managed through the personal access field.")
            for role in roles:
                _role_permissions_and_scopes(cur, role["role_id"], authz)

            desired_permissions = _validate_permissions(cur, permission_codes, authz)
            desired_scopes = _validate_scopes(cur, scopes, authz)
            _require_pairs(authz, desired_permissions, desired_scopes)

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
            wanted_role_ids = set(role_ids)
            if target["status"] == "active" and _is_admin(cur, user_id) and \
                    not any(role["is_system"] and role["name"] == "Administrator" for role in roles) and \
                    _active_admin_count(cur) <= 1:
                raise _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator role cannot be removed.")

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
                       source_ip=source_ip)
        conn.commit()
        return after
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def list_users(connect, principal, q: str | None, status: str | None, limit: int, offset: int) -> dict:
    if status is not None and status not in {"pending", "active", "disabled"}:
        raise _refuse(422, "USER_STATUS_INVALID", "Choose pending, active, or disabled.")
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
        conn = connect()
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
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def get_user(connect, principal, user_id: int) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            active_admin_count = _active_admin_count(cur)
            cur.execute(f"""{_USER_SELECT} WHERE u.user_id=%s""", (user_id,))
            row = cur.fetchone()
            if row is None:
                raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
            return _user_summary(cur, row, actor_id=principal.user_id,
                                 active_admin_count=active_admin_count)
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def update_user(connect, principal, authz, user_id: int, changes: dict, source_ip: str | None) -> dict:
    if not changes:
        raise _refuse(422, "USER_UPDATE_EMPTY", "Provide at least one user field to change.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute(_LAST_ADMIN_LOCK)
            cur.execute("""SELECT user_id,email,display_name,status,expires_at,created_at,last_login_at
                             FROM users WHERE user_id=%s FOR UPDATE""", (user_id,))
            user = cur.fetchone()
            if user is None:
                raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
            if not rbac.target_within_actor(cur, user_id, authz):
                raise _refuse(403, "USER_TARGET_PRIVILEGED",
                              "You cannot manage an account with permissions or scopes you do not hold.")
            if "email" in changes:
                email = (changes["email"] or "").strip().lower()
                if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
                    raise _refuse(422, "USER_EMAIL_INVALID", "Provide a valid email address.")
                changes["email"] = email
            if "display_name" in changes:
                display = (changes["display_name"] or "").strip()
                if not display:
                    raise _refuse(422, "USER_DISPLAY_NAME_INVALID", "Display name must not be blank.")
                changes["display_name"] = display
            if "status" in changes and changes["status"] not in {"pending", "active", "disabled"}:
                raise _refuse(422, "USER_STATUS_INVALID", "Choose pending, active, or disabled.")
            if changes.get("status") == "disabled" and principal.user_id == user_id:
                raise _refuse(409, "CANNOT_MODIFY_SELF", "You cannot disable your own account.")
            requested_role_ids = None
            role_names = None
            access_before = _access_snapshot(cur, user_id) if "role_ids" in changes else None
            if "role_ids" in changes:
                requested_role_ids = list(dict.fromkeys(changes.pop("role_ids") or []))
                if any(isinstance(role_id, bool) or not isinstance(role_id, int) or role_id < 1
                       for role_id in requested_role_ids):
                    raise _refuse(422, "USER_ROLES_INVALID", "Role IDs must be positive integers.")
                cur.execute("SELECT role_id,name,is_system,personal_user_id FROM roles "
                            "WHERE role_id=ANY(%s) ORDER BY role_id", (requested_role_ids,))
                roles = cur.fetchall()
                if len(roles) != len(requested_role_ids):
                    raise _refuse(422, "USER_ROLES_INVALID", "One or more selected roles do not exist.")
                for role in roles:
                    if role["personal_user_id"] is not None:
                        raise _refuse(409, "PERSONAL_ROLE_ASSIGNMENT",
                                      "Personal roles are managed through the user's access endpoint.")
                    _role_permissions_and_scopes(cur, role["role_id"], authz)
                role_names = [row["name"] for row in roles]
            new_status = changes.get("status", user["status"])
            currently_admin = _is_admin(cur, user_id)
            if user["status"] == "active" and currently_admin and new_status != "active" and _active_admin_count(cur) <= 1:
                raise _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be disabled or set pending.")
            if requested_role_ids is not None and user["status"] == "active" and currently_admin:
                administrator_role = next((r["role_id"] for r in roles if r["is_system"] and r["name"] == "Administrator"), None)
                if administrator_role is None and _active_admin_count(cur) <= 1:
                    raise _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator role cannot be removed.")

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
                   detail=detail, source_ip=source_ip)
            active_admin_count = _active_admin_count(cur)
            cur.execute(f"""{_USER_SELECT} WHERE u.user_id=%s""", (user_id,))
            updated = _user_summary(cur, cur.fetchone(), actor_id=principal.user_id,
                                    active_admin_count=active_admin_count)
        conn.commit()
        return updated
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def delete_user(connect, principal, authz, user_id: int, confirm_email: Any, source_ip: str | None) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute(_LAST_ADMIN_LOCK)
            cur.execute("SELECT user_id,email,display_name,status FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            user = cur.fetchone()
            if user is None:
                raise _refuse(404, "USER_NOT_FOUND", "The user does not exist.")
            if not rbac.target_within_actor(cur, user_id, authz):
                raise _refuse(403, "USER_TARGET_PRIVILEGED",
                              "You cannot manage an account with permissions or scopes you do not hold.")
            if principal.user_id == user_id:
                raise _refuse(409, "CANNOT_MODIFY_SELF", "You cannot permanently delete your own account.")
            provided_email = confirm_email
            if (not isinstance(provided_email, str) or not provided_email.strip()
                    or provided_email.strip().casefold() != user["email"].strip().casefold()):
                raise _refuse(422, "DELETE_CONFIRMATION_REQUIRED",
                              "Provide the user's exact email in confirm_email to permanently delete this account.")
            if user["status"] == "active" and _is_admin(cur, user_id) and _active_admin_count(cur) <= 1:
                raise _refuse(409, "LAST_ADMINISTRATOR", "The last active Administrator cannot be deleted.")
            if user["status"] == "active":
                raise _refuse(409, "USER_MUST_BE_DISABLED_FIRST",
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
            cur.execute("""SELECT d.dashboard_id, d.name, count(g.grant_id) AS recipients FROM dashboards d
                             LEFT JOIN dashboard_grants g USING(dashboard_id)
                            WHERE d.owner_user_id=%s GROUP BY d.dashboard_id, d.name ORDER BY d.dashboard_id""", (user_id,))
            owned_dashboards = cur.fetchall()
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
                "dashboards": len(owned_dashboards),
                "dashboards_shared": sum(1 for d in owned_dashboards if d["recipients"]),
                "dashboard_shares": sum(d["recipients"] for d in owned_dashboards),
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
                   source_ip=source_ip)
            for shared in (d for d in owned_dashboards if d["recipients"]):
                _audit(cur, principal, action="dashboard.deleted_with_owner", target_type="dashboard",
                       target_id=shared["dashboard_id"],
                       detail={"dashboard_name": shared["name"], "owner_user_id": user_id, "recipients": shared["recipients"]},
                       source_ip=source_ip)
            cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
        conn.commit()
        return {"status": "deleted", "user_id": user_id, "removed": removed}
    except IdentityRefusal:
        raise
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()


def list_audit(connect, action: str | None, actor_user_id: int | None, target_type: str | None, target_id: str | None,
               occurred_after: datetime | None, occurred_before: datetime | None, limit: int, offset: int,
               exclude_actions: Sequence[str] | None = None) -> dict:
    if occurred_after and occurred_before and occurred_after > occurred_before:
        raise _refuse(422, "AUDIT_FILTER_INVALID", "occurred_after must not be later than occurred_before.")
    clauses, params = ["TRUE"], []
    for column, value in (("action", action), ("actor_user_id", actor_user_id),
                          ("target_type", target_type), ("target_id", target_id)):
        if value is not None:
            clauses.append(f"{column}=%s")
            params.append(value)
    if exclude_actions:
        clauses.append("action <> ALL(%s)")
        params.append(list(exclude_actions))
    if occurred_after is not None:
        clauses.append("occurred_at >= %s")
        params.append(occurred_after)
    if occurred_before is not None:
        clauses.append("occurred_at <= %s")
        params.append(occurred_before)
    where = " AND ".join(clauses)
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) AS n FROM audit_log WHERE {where}", tuple(params))
            total = cur.fetchone()["n"]
            cur.execute(f"""SELECT audit_id,occurred_at,actor_user_id,actor_email,action,target_type,target_id,detail,source_ip
                               FROM audit_log WHERE {where} ORDER BY occurred_at DESC,audit_id DESC LIMIT %s OFFSET %s""",
                        tuple(params + [limit, offset]))
            items = cur.fetchall()
        return {"items": items, "total": total, "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None}
    except IdentityRefusal:
        raise
    except Exception as exc:
        raise _failure(exc)
    finally:
        if conn is not None:
            conn.close()
