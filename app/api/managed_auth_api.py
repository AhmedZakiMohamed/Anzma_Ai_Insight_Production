"""Managed local-account bootstrap and browser session endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
import re
from uuid import UUID

from app.domain.authorization import ALL, PERSONNEL_CATEGORY, ROLE_DEFINITIONS, RoleGrant, scope_is_subset
from app.services import managed_identity as identity
from app.services.rate_limit import InMemoryTokenBucket, RateLimitSettings
from app.security import token_from_authorization


_login_limiter = InMemoryTokenBucket(RateLimitSettings(per_minute=10, burst=5))


class BootstrapBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=160)
    password: SecretStr


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr


class RoleGrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_code: str = Field(min_length=1, max_length=64)
    building_codes: list[str] = Field(min_length=1, max_length=100)
    system_codes: list[str] = Field(min_length=1, max_length=100)
    data_categories: list[str] = Field(min_length=1, max_length=100)

    @field_validator("building_codes", "system_codes", "data_categories")
    @classmethod
    def validate_scope_values(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if any(not re.fullmatch(r"\*|[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value) for value in cleaned):
            raise ValueError("Scope values must be valid codes.")
        if "*" in cleaned and len(set(cleaned)) != 1:
            raise ValueError("A wildcard must be the only value in its scope.")
        return list(dict.fromkeys(cleaned))


class CreateUserBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=160)
    password: SecretStr
    grants: list[RoleGrantBody] = Field(min_length=1, max_length=16)


class ReplaceGrantsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grants: list[RoleGrantBody] = Field(min_length=1, max_length=16)


def create_router(connect, *, cookie_secure: bool = False) -> APIRouter:
    router = APIRouter(tags=["Managed identity"])

    @router.post("/auth/bootstrap", summary="Create the first local administrator once")
    def bootstrap(body: BootstrapBody, authorization: str | None = Header(default=None)):
        token = token_from_authorization(authorization)
        if not identity.authenticate_deployment_token(token):
            return JSONResponse(status_code=401, content={"detail": {"code": "BOOTSTRAP_UNAUTHORIZED",
                "message": "Deployment bootstrap authorization failed."}})
        try:
            principal = identity.create_bootstrap_administrator(
                connect, email=body.email, display_name=body.display_name,
                password=body.password.get_secret_value(), bootstrap_authorized=True)
        except identity.IdentityError as exc:
            status = 409 if "already complete" in str(exc) else 422
            return JSONResponse(status_code=status, content={"detail": {"code": "BOOTSTRAP_REJECTED",
                "message": str(exc)}})
        return {"status": "bootstrap_complete", "user": {
            "id": principal.user_id, "email": principal.email, "display_name": principal.display_name}}

    @router.post("/auth/login", summary="Sign in using a managed local account")
    def login(body: LoginBody, request: Request):
        client_key = request.client.host if request.client else "unknown"
        retry_after = _login_limiter.retry_after(client_key)
        if retry_after is not None:
            return JSONResponse(status_code=429, content={"detail": {"code": "LOGIN_RATE_LIMITED",
                "message": "Too many sign-in attempts. Try again shortly."}},
                headers={"Retry-After": str(retry_after)})
        if len(body.password.get_secret_value()) > 1024:
            return JSONResponse(status_code=401, content={"detail": {"code": "LOGIN_FAILED",
                "message": "Email or password is incorrect."}})
        result = identity.create_session(connect, email=body.email,
                                         password=body.password.get_secret_value())
        if result is None:
            return JSONResponse(status_code=401, content={"detail": {"code": "LOGIN_FAILED",
                "message": "Email or password is incorrect."}}, headers={"WWW-Authenticate": "AnzmaSession"})
        principal, session_secret, csrf_secret, expires = result
        response = JSONResponse({"user": _public_user(principal),
                                 "expires_at": expires.isoformat().replace("+00:00", "Z")})
        response.set_cookie("anzma_session", session_secret, max_age=int(identity.SESSION_TTL.total_seconds()),
                            httponly=True, secure=cookie_secure, samesite="strict", path="/")
        response.set_cookie("anzma_csrf", csrf_secret, max_age=int(identity.SESSION_TTL.total_seconds()),
                            httponly=False, secure=cookie_secure, samesite="strict", path="/")
        return response

    @router.get("/auth/me", summary="Return the authenticated user's role grants")
    def me(request: Request):
        principal = getattr(request.state, "principal", None)
        if principal is None:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_REQUIRED",
                "message": "Sign in is required."}})
        return {"user": _public_user(principal)}

    @router.get("/api/v1/users", summary="List managed accounts")
    def list_users(request: Request):
        actor = getattr(request.state, "principal", None)
        if actor is None or not _has_global_permission(actor.grants, "users.read"):
            return JSONResponse(status_code=403, content={"detail": {"code": "USER_DIRECTORY_DENIED",
                "message": "A global user-administration grant is required."}})
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT u.user_id,u.email,u.display_name,u.active,u.created_at,u.last_login_at,
                                  COALESCE(jsonb_agg(jsonb_build_object(
                                      'role_code',g.role_code,'building_codes',g.building_codes,
                                      'system_codes',g.system_codes,'data_categories',g.data_categories))
                                      FILTER (WHERE g.grant_id IS NOT NULL), '[]'::jsonb) AS grants
                             FROM app_users u LEFT JOIN app_user_role_grants g
                               ON g.user_id=u.user_id AND g.revoked_at IS NULL
                            GROUP BY u.user_id ORDER BY lower(u.email)""")
            rows = cur.fetchall()
        return {"users": [{"id": str(row["user_id"]), "email": row["email"],
                            "display_name": row["display_name"], "active": row["active"],
                            "created_at": row["created_at"].isoformat(),
                            "last_login_at": row["last_login_at"].isoformat() if row["last_login_at"] else None,
                            "grants": row["grants"]} for row in rows]}

    @router.post("/api/v1/users", status_code=201, summary="Create a scoped customer user")
    def create_user(body: CreateUserBody, request: Request):
        actor = getattr(request.state, "principal", None)
        if actor is None:
            return JSONResponse(status_code=401, content={"detail": {"code": "AUTH_REQUIRED",
                "message": "A managed administrator session is required."}})
        if len(body.password.get_secret_value()) > 1024:
            return JSONResponse(status_code=422, content={"detail": {"code": "ACCOUNT_INVALID",
                "message": "Password is too long."}})

        grants = []
        for item in body.grants:
            definition = ROLE_DEFINITIONS.get(item.role_code)
            requested = RoleGrant(item.role_code, frozenset(item.building_codes),
                                  frozenset(item.system_codes), frozenset(item.data_categories))
            if definition is None or not _can_assign_grant(actor.grants, requested):
                return JSONResponse(status_code=403, content={"detail": {"code": "ROLE_ASSIGNMENT_DENIED",
                    "message": "The requested role or scope is not permitted."}})
            grants.append(requested)

        try:
            email, display_name = identity.validate_account(
                body.email, body.display_name, body.password.get_secret_value())
            password_hash = identity.hash_password(body.password.get_secret_value())
            with connect() as conn, conn.cursor() as cur:
                if any(_is_global_admin(grant) for grant in grants):
                    cur.execute("SELECT pg_advisory_xact_lock(%s)", (915300412,))
                cur.execute("""INSERT INTO app_users(email, display_name, password_hash)
                               VALUES (%s,%s,%s) RETURNING user_id""",
                            (email, display_name, password_hash))
                user_id = cur.fetchone()["user_id"]
                for grant in grants:
                    cur.execute("""INSERT INTO app_user_role_grants
                                      (user_id, role_code, building_codes, system_codes, data_categories, granted_by)
                                    VALUES (%s,%s,%s,%s,%s,%s)""",
                                (user_id, grant.role_code, sorted(grant.building_codes),
                                 sorted(grant.system_codes), sorted(grant.data_categories), actor.user_id))
                cur.execute("""INSERT INTO app_authorization_audit
                                  (actor_user_id, action_code, subject_type, subject_id, scope, outcome)
                                VALUES (%s,'USER_CREATED','USER',%s,%s::jsonb,'SUCCESS')""",
                            (actor.user_id, str(user_id), _scope_json(grants)))
        except identity.IdentityError as exc:
            return JSONResponse(status_code=422, content={"detail": {"code": "ACCOUNT_INVALID",
                "message": str(exc)}})
        except Exception as exc:
            # Do not return DB messages that may include submitted identifiers.
            if getattr(exc, "pgcode", None) == "23505":
                return JSONResponse(status_code=409, content={"detail": {"code": "ACCOUNT_EXISTS",
                    "message": "An account with that email address already exists."}})
            raise
        return {"id": str(user_id), "email": email, "display_name": display_name,
                "roles": [{"code": grant.role_code,
                           "buildings": sorted(grant.building_codes),
                           "systems": sorted(grant.system_codes),
                           "data_categories": sorted(grant.data_categories)} for grant in grants]}

    @router.put("/api/v1/users/{user_id}/grants", summary="Replace a user's scoped role grants")
    def replace_user_grants(user_id: UUID, body: ReplaceGrantsBody, request: Request):
        actor = getattr(request.state, "principal", None)
        if actor is None or str(user_id) == actor.user_id:
            return JSONResponse(status_code=403, content={"detail": {"code": "ROLE_ASSIGNMENT_DENIED",
                "message": "You cannot change your own role grants through this operation."}})
        grants = []
        for item in body.grants:
            requested = RoleGrant(item.role_code, frozenset(item.building_codes),
                                  frozenset(item.system_codes), frozenset(item.data_categories))
            if item.role_code not in ROLE_DEFINITIONS or not _can_assign_grant(actor.grants, requested):
                return JSONResponse(status_code=403, content={"detail": {"code": "ROLE_ASSIGNMENT_DENIED",
                    "message": "The requested role or scope is not permitted."}})
            grants.append(requested)
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (915300412,))
            cur.execute("SELECT user_id FROM app_users WHERE user_id=%s AND active FOR UPDATE", (str(user_id),))
            if cur.fetchone() is None:
                return JSONResponse(status_code=404, content={"detail": {"code": "USER_NOT_FOUND",
                    "message": "The active account was not found."}})
            cur.execute("""SELECT EXISTS (SELECT 1 FROM app_user_role_grants
                              WHERE user_id=%s AND role_code='administrator' AND revoked_at IS NULL
                                AND building_codes @> ARRAY['*']::text[]
                                AND system_codes @> ARRAY['*']::text[]
                                AND data_categories @> ARRAY['*']::text[]) AS is_global_admin""", (str(user_id),))
            is_global_admin = cur.fetchone()["is_global_admin"]
            if is_global_admin and not any(_is_global_admin(grant) for grant in grants):
                cur.execute("""SELECT EXISTS (
                                   SELECT 1 FROM app_users u JOIN app_user_role_grants g USING(user_id)
                                    WHERE u.active AND u.user_id<>%s AND g.revoked_at IS NULL
                                      AND g.role_code='administrator'
                                      AND g.building_codes @> ARRAY['*']::text[]
                                      AND g.system_codes @> ARRAY['*']::text[]
                                      AND g.data_categories @> ARRAY['*']::text[]
                               ) AS another_admin""", (str(user_id),))
                if not cur.fetchone()["another_admin"]:
                    return JSONResponse(status_code=409, content={"detail": {"code": "LAST_ADMIN_PROTECTED",
                        "message": "The last active global administrator must retain a global administrator grant."}})
            cur.execute("UPDATE app_user_role_grants SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
                        (str(user_id),))
            for grant in grants:
                cur.execute("""INSERT INTO app_user_role_grants
                                  (user_id,role_code,building_codes,system_codes,data_categories,granted_by)
                                VALUES (%s,%s,%s,%s,%s,%s)""",
                            (str(user_id), grant.role_code, sorted(grant.building_codes),
                             sorted(grant.system_codes), sorted(grant.data_categories), actor.user_id))
            cur.execute("""INSERT INTO app_authorization_audit
                              (actor_user_id,action_code,subject_type,subject_id,scope,outcome)
                            VALUES (%s,'USER_GRANTS_REPLACED','USER',%s,%s::jsonb,'SUCCESS')""",
                        (actor.user_id, str(user_id), _scope_json(grants)))
        return {"id": str(user_id), "grants": [{"role_code": grant.role_code,
                "building_codes": sorted(grant.building_codes), "system_codes": sorted(grant.system_codes),
                "data_categories": sorted(grant.data_categories)} for grant in grants]}

    @router.post("/api/v1/users/{user_id}/deactivate", summary="Deactivate a user and revoke sessions")
    def deactivate_user(user_id: UUID, request: Request):
        actor = getattr(request.state, "principal", None)
        if actor is None or str(user_id) == actor.user_id or not _has_global_permission(actor.grants, "users.manage"):
            return JSONResponse(status_code=403, content={"detail": {"code": "USER_DEACTIVATION_DENIED",
                "message": "A separate global administrator grant is required."}})
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (915300412,))
            cur.execute("SELECT active FROM app_users WHERE user_id=%s FOR UPDATE", (str(user_id),))
            row = cur.fetchone()
            if row is None:
                return JSONResponse(status_code=404, content={"detail": {"code": "USER_NOT_FOUND",
                    "message": "The account was not found."}})
            if not row["active"]:
                return {"status": "already_inactive", "id": str(user_id)}
            cur.execute("""SELECT EXISTS (
                               SELECT 1 FROM app_users u JOIN app_user_role_grants g USING(user_id)
                                WHERE u.active AND u.user_id<>%s AND g.revoked_at IS NULL
                                  AND g.role_code='administrator'
                                  AND g.building_codes @> ARRAY['*']::text[]
                                  AND g.system_codes @> ARRAY['*']::text[]
                                  AND g.data_categories @> ARRAY['*']::text[]
                           ) AS another_admin""", (str(user_id),))
            another_admin = cur.fetchone()["another_admin"]
            cur.execute("""SELECT EXISTS (SELECT 1 FROM app_user_role_grants
                              WHERE user_id=%s AND role_code='administrator' AND revoked_at IS NULL
                                AND building_codes @> ARRAY['*']::text[]
                                AND system_codes @> ARRAY['*']::text[]
                                AND data_categories @> ARRAY['*']::text[]) AS is_global_admin""", (str(user_id),))
            if cur.fetchone()["is_global_admin"] and not another_admin:
                return JSONResponse(status_code=409, content={"detail": {"code": "LAST_ADMIN_PROTECTED",
                    "message": "The last active global administrator cannot be deactivated."}})
            cur.execute("UPDATE app_users SET active=FALSE,updated_at=now() WHERE user_id=%s", (str(user_id),))
            cur.execute("UPDATE app_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
                        (str(user_id),))
            cur.execute("""INSERT INTO app_authorization_audit
                              (actor_user_id,action_code,subject_type,subject_id,scope,outcome)
                            VALUES (%s,'USER_DEACTIVATED','USER',%s,'{}'::jsonb,'SUCCESS')""",
                        (actor.user_id, str(user_id)))
        return {"status": "deactivated", "id": str(user_id)}

    @router.post("/api/v1/users/{user_id}/activate", summary="Reactivate a managed account")
    def activate_user(user_id: UUID, request: Request):
        actor = getattr(request.state, "principal", None)
        if actor is None or not _has_global_permission(actor.grants, "users.manage"):
            return JSONResponse(status_code=403, content={"detail": {"code": "USER_ACTIVATION_DENIED",
                "message": "A global user-administration grant is required."}})
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (915300412,))
            cur.execute("UPDATE app_users SET active=TRUE,updated_at=now() WHERE user_id=%s RETURNING active",
                        (str(user_id),))
            if cur.fetchone() is None:
                return JSONResponse(status_code=404, content={"detail": {"code": "USER_NOT_FOUND",
                    "message": "The account was not found."}})
            cur.execute("""INSERT INTO app_authorization_audit
                              (actor_user_id,action_code,subject_type,subject_id,scope,outcome)
                            VALUES (%s,'USER_ACTIVATED','USER',%s,'{}'::jsonb,'SUCCESS')""",
                        (actor.user_id, str(user_id)))
        return {"status": "active", "id": str(user_id)}

    return router


def _public_user(principal):
    roles = []
    for grant in principal.grants:
        definition = ROLE_DEFINITIONS.get(grant.role_code)
        if definition is None:
            continue
        roles.append({"code": grant.role_code, "name": definition.label,
                      "permissions": sorted(definition.permissions),
                      "buildings": sorted(grant.building_codes),
                      "systems": sorted(grant.system_codes),
                      "data_categories": sorted(grant.data_categories)})
    return {"id": principal.user_id, "email": principal.email,
            "display_name": principal.display_name, "roles": roles}


def _can_assign_grant(actor_grants: tuple[RoleGrant, ...], requested: RoleGrant) -> bool:
    if PERSONNEL_CATEGORY in requested.data_categories:
        return False
    for grant in actor_grants:
        role = ROLE_DEFINITIONS.get(grant.role_code)
        if role is None or not {"users.manage", "roles.assign"}.issubset(role.permissions):
            continue
        if (scope_is_subset(requested.building_codes, grant.building_codes) and
                scope_is_subset(requested.system_codes, grant.system_codes) and
                scope_is_subset(requested.data_categories, grant.data_categories)):
            if requested.role_code == "administrator" and not (
                    grant.role_code == "administrator" and
                    grant.building_codes == frozenset({ALL}) and
                    grant.system_codes == frozenset({ALL}) and
                    grant.data_categories == frozenset({ALL})):
                continue
            return True
    return False


def _has_global_permission(grants: tuple[RoleGrant, ...], permission: str) -> bool:
    return any(
        (role := ROLE_DEFINITIONS.get(grant.role_code)) is not None
        and permission in role.permissions
        and grant.building_codes == frozenset({ALL})
        and grant.system_codes == frozenset({ALL})
        and grant.data_categories == frozenset({ALL})
        for grant in grants
    )


def _is_global_admin(grant: RoleGrant) -> bool:
    return (grant.role_code == "administrator" and grant.building_codes == frozenset({ALL})
            and grant.system_codes == frozenset({ALL}) and grant.data_categories == frozenset({ALL}))


def _scope_json(grants: list[RoleGrant]) -> str:
    import json
    return json.dumps([{"role": g.role_code, "buildings": sorted(g.building_codes),
                        "systems": sorted(g.system_codes), "data_categories": sorted(g.data_categories)}
                       for g in grants], separators=(",", ":"))
