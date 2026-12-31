"""Account flows of the Identity box (private): sign-in, sign-out, the public account links (accept an invitation, reset a password,
ask for a reset mail) and the invitations and links issued by an administrator. Moved, not redesigned (step 22d), from the handlers
of ``app/api/auth_api.py`` (Ahmed's code): the SQL, the audit rows, the rollback and commit points, the rate limits, the mail
calls and every message text are unchanged. What differs: each function takes what it needs (``connect``, ``mailer``) as arguments,
the HTTP request is replaced by plain values (``source_ip``, ``user_agent``, the caller's principal and authorization), and the
places that answered ``_error(...)`` / ``_account_error(...)`` / ``_email_error_response(...)`` raise ``IdentityRefusal`` with the
same status, code, message and ``Retry-After`` (the edge turns it into the same JSON). Logger ``anzma.auth`` is kept."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.boxes.identity.api import PasswordResetMail
from app.boxes.identity.errors import AuthBackendUnavailable, IdentityRefusal
from app.boxes.identity.impl import account_tokens, auth_service, rbac
from app.boxes.identity.impl.email_service import EmailConfigurationError, EmailDeliveryError
from app.boxes.identity.impl.security import db_error_types

logger = logging.getLogger("anzma.auth")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_STATUS = {
    auth_service.INVALID_CREDENTIALS: 401,
    auth_service.ACCOUNT_LOCKED: 429,
    auth_service.ACCOUNT_PENDING: 403,
    auth_service.ACCOUNT_DISABLED: 403,
    auth_service.ACCOUNT_EXPIRED: 403,
}


def _message(code: str, retry_after: int | None) -> str:
    if code == auth_service.ACCOUNT_LOCKED:
        minutes = max(1, -(-(retry_after or 60) // 60))
        return f"Too many failed attempts. Try again in about {minutes} minute(s)."
    return {
        auth_service.INVALID_CREDENTIALS: "Email or password is incorrect.",
        auth_service.ACCOUNT_PENDING: "Your account is waiting for an administrator to approve it.",
        auth_service.ACCOUNT_DISABLED: "This account is disabled. Contact your administrator.",
        auth_service.ACCOUNT_EXPIRED: "This account has expired. Contact your administrator.",
    }.get(code, "Sign-in failed.")


def _refuse(status: int, code: str, message: str, retry_after: int | None = None) -> IdentityRefusal:
    return IdentityRefusal(status, code, message, retry_after)


def _account_refusal(exc: account_tokens.AccountTokenError) -> IdentityRefusal:
    return IdentityRefusal(exc.status, exc.code, str(exc))


def _token_audit(cur, *, actor_id: int | None, actor_email: str | None, action: str, user_id: int,
                 detail: dict, source_ip: str | None) -> None:
    cur.execute(auth_service.SQL_AUDIT, (actor_id, actor_email, action, str(user_id), json.dumps(detail), source_ip))


def _link(path: str, raw_token: str) -> str:
    # Relative URL keeps host-header values out of generated links. Secret is in a fragment, never a request path.
    return f"{path}#token={raw_token}"


def _email_refusal(exc: Exception) -> IdentityRefusal:
    if isinstance(exc, EmailConfigurationError):
        logger.error("Account email is not configured: %s", str(exc))
        return _refuse(503, "ACCOUNT_EMAIL_NOT_CONFIGURED",
                       "Account email is not configured. Ask an administrator to check the mail settings.")
    logger.error("Account email delivery failed (exception_type=%s).", type(exc).__name__)
    return _refuse(503, "ACCOUNT_EMAIL_DELIVERY_FAILED",
                   "The account change was saved, but the email provider did not accept the message. Retry after checking mail settings.")


def deliver_password_reset(mailer, mail) -> None:
    """Background delivery of the self-service reset mail (was ``_email_reset_in_background``)."""
    try:
        mailer.send_password_reset(mail.recipient, mail.display_name, mail.raw_token, mail.expires_at, settings=mail.settings)
    except (EmailConfigurationError, EmailDeliveryError) as exc:
        # The public response is deliberately identical for known/unknown accounts. Never log address/token/URL.
        logger.error("Self-service password-reset email was not delivered (error_type=%s).", type(exc).__name__)


def _role_scope_is_assignable(role_scopes, authz) -> bool:
    """A manager may assign a role only when their own scopes cover every scope on that role."""
    return all(any(
        (actor_scope.building_id is None or actor_scope.building_id == role_scope["building_id"])
        and (actor_scope.system_type_code is None or
             actor_scope.system_type_code == role_scope["system_type_code"])
        for actor_scope in authz.scopes
    ) for role_scope in role_scopes)


def accept_account_token(connect, *, token: Any, password: Any, purpose: str, source_ip: str | None) -> None:
    if not account_tokens.valid_token_shape(token):
        raise _refuse(400, "ACCOUNT_TOKEN_INVALID", "This link is invalid or no longer available.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            account_tokens.accept(cur, raw_token=token, password=password, purpose=purpose, source_ip=source_ip)
        conn.commit()
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        raise _account_refusal(exc) from exc
    except AuthBackendUnavailable:
        raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, db_error_types()):
            logger.warning("account token action: database error: %s", type(exc).__name__)
            raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.") from exc
        raise
    finally:
        if conn is not None:
            conn.close()


def request_password_reset(connect, mailer, email: Any, source_ip: str | None) -> PasswordResetMail | None:
    """None when no mail is to be sent (the edge answers 202 either way); else the mail to send in the background."""
    # Validate mail configuration before looking up an address, so missing settings do not reveal account state.
    try:
        settings = mailer.settings()
    except EmailConfigurationError as exc:
        raise _email_refusal(exc) from exc

    if not isinstance(email, str):
        return None
    email = email.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        return None

    conn = None
    issued = None
    recipient = display_name = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("""SELECT user_id,email,display_name,status,auth_provider,password_hash,expires_at,is_vendor
                             FROM users WHERE email=%s FOR UPDATE""", (email,))
            user = cur.fetchone()
            now = datetime.now(timezone.utc)
            # Never mail an Anzma reset link through the client's mail server: whoever reads it could sign in as Anzma.
            eligible = bool(user and not user.get("is_vendor") and user["status"] == "active" and user["auth_provider"] == "local"
                            and user["password_hash"]
                            and (user["expires_at"] is None or user["expires_at"] > now))
            if eligible:
                issued = account_tokens.issue(cur, user_id=user["user_id"], purpose="password_reset",
                                              created_by=None, now=now)
                _token_audit(cur, actor_id=None, actor_email=None, action="auth.password_reset_requested",
                             user_id=user["user_id"], detail={"method": "self_service"},
                             source_ip=source_ip)
                recipient, display_name = user["email"], user["display_name"]
        conn.commit()
    except AuthBackendUnavailable:
        if conn is not None:
            conn.rollback()
        raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if isinstance(exc, db_error_types()):
            logger.warning("password reset request: database error type=%s", type(exc).__name__)
            raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.") from exc
        raise
    finally:
        if conn is not None:
            conn.close()

    if issued is None:
        return None
    return PasswordResetMail(recipient, display_name, issued.raw_token, issued.expires_at, settings)


def create_invitation(connect, mailer, principal, authz, *, email: str, display_name: str, roles: list[str],
                      expires_at: datetime | None, source_ip: str | None) -> dict:
    email = email.strip().lower()
    display_name = display_name.strip()
    role_names = list(dict.fromkeys(name.strip().lower() for name in roles if name.strip()))
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email) or not display_name or not role_names:
        raise _refuse(422, "ACCOUNT_INVITE_INVALID", "Email, display name, and at least one role are required.")
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,status FROM users WHERE email=%s FOR UPDATE", (email,))
            existing = cur.fetchone()
            if existing:
                code = "ACCOUNT_ALREADY_ACTIVE" if existing["status"] == "active" else "ACCOUNT_ALREADY_EXISTS"
                conn.rollback()
                raise _refuse(409, code, "This email already belongs to an account; use the appropriate account action.")
            cur.execute("""SELECT r.role_id,r.name,COALESCE(array_agg(DISTINCT rp.permission_code)
                                  FILTER (WHERE rp.permission_code IS NOT NULL),'{}') AS permissions
                             FROM roles r LEFT JOIN role_permissions rp USING(role_id)
                            WHERE lower(r.name)=ANY(%s) GROUP BY r.role_id,r.name ORDER BY r.role_id""",
                        (role_names,))
            found_roles = cur.fetchall()
            if len(found_roles) != len(role_names):
                raise account_tokens.AccountTokenError("ACCOUNT_ROLE_UNKNOWN", "One or more selected roles do not exist.", 422)
            granted = set(authz.permissions)
            if "*" not in granted and any(not set(role["permissions"]).issubset(granted) for role in found_roles):
                raise account_tokens.AccountTokenError("ACCOUNT_ROLE_ESCALATION", "You cannot assign permissions you do not hold.", 403)
            for role in found_roles:
                cur.execute("SELECT building_id,system_type_code FROM role_scopes WHERE role_id=%s",
                            (role["role_id"],))
                scopes = cur.fetchall()
                if scopes and not _role_scope_is_assignable(scopes, authz):
                    raise account_tokens.AccountTokenError(
                        "ACCOUNT_ROLE_SCOPE_ESCALATION",
                        "You cannot assign a role with building or system scopes you do not hold.", 403)
                if not rbac.holds_pairs(authz, [(code, row["building_id"], row["system_type_code"])
                                                for code in role["permissions"] for row in scopes]):
                    raise account_tokens.AccountTokenError(
                        "ACCOUNT_ROLE_SCOPE_ESCALATION",
                        "You cannot assign a permission in a building or system where you do not hold it.", 403)
            cur.execute("""INSERT INTO users(email,display_name,password_hash,auth_provider,status,created_by)
                           VALUES (%s,%s,NULL,'local','pending',%s) RETURNING user_id""",
                        (email, display_name, principal.user_id))
            user_id = cur.fetchone()["user_id"]
            for role in found_roles:
                cur.execute("INSERT INTO user_roles(user_id,role_id,assigned_by) VALUES (%s,%s,%s)",
                            (user_id, role["role_id"], principal.user_id))
            issued = account_tokens.issue(cur, user_id=user_id, purpose="invite", created_by=principal.user_id,
                                          expires_at=expires_at)
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email,
                         action="auth.invite_created", user_id=user_id,
                         detail={"roles": [role["name"] for role in found_roles], "expires_at": issued.expires_at.isoformat()},
                         source_ip=source_ip)
        conn.commit()
        conn.close()
        conn = None
        try:
            mailer.send_invitation(email, display_name, issued.raw_token, issued.expires_at)
        except (EmailConfigurationError, EmailDeliveryError) as exc:
            raise _email_refusal(exc) from exc
        return {"user_id": user_id, "status": "pending", "invite_url": _link("/accept-invite", issued.raw_token),
                "expires_at": issued.expires_at.isoformat(), "email_status": "sent"}
    except IdentityRefusal:
        raise
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        raise _account_refusal(exc) from exc
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        if getattr(exc, "sqlstate", None) == "23505" or getattr(exc, "pgcode", None) == "23505":
            raise _refuse(409, "ACCOUNT_ALREADY_EXISTS", "This email already belongs to an account.") from exc
        raise
    finally:
        if conn is not None:
            conn.close()


def revoke_invitation(connect, principal, authz, user_id: int, source_ip: str | None) -> dict:
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            if not rbac.target_within_actor(cur, user_id, authz):
                raise _refuse(403, "USER_TARGET_PRIVILEGED",
                              "You cannot manage an account with permissions or scopes you do not hold.")
            cur.execute("""UPDATE account_tokens SET revoked_at=now()
                             WHERE user_id=%s AND purpose='invite' AND used_at IS NULL AND revoked_at IS NULL
                             RETURNING account_token_id""", (user_id,))
            changed = bool(cur.fetchone())
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email,
                         action="auth.invite_revoked", user_id=user_id, detail={"found": changed},
                         source_ip=source_ip)
        conn.commit()
        if not changed:
            raise _refuse(404, "ACCOUNT_INVITE_NOT_FOUND", "No active invitation was found.")
        return {"status": "revoked"}
    finally:
        if conn is not None:
            conn.close()


def issue_account_link(connect, mailer, principal, authz, user_id: int, *, purpose: str, source_ip: str | None) -> dict:
    action = "auth.invite_resent" if purpose == "invite" else "auth.password_reset_link_created"
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,email,display_name,status,is_vendor FROM users WHERE user_id=%s FOR UPDATE", (user_id,))
            user = cur.fetchone()
            expected_status = "pending" if purpose == "invite" else "active"
            if user is None or user["status"] != expected_status:
                raise account_tokens.AccountTokenError("ACCOUNT_TOKEN_TARGET_INVALID", "The target account is unavailable.", 404)
            if not rbac.target_within_actor(cur, user_id, authz):
                raise account_tokens.AccountTokenError(
                    "USER_TARGET_PRIVILEGED",
                    "You cannot manage an account with permissions or scopes you do not hold.", 403)
            issued = account_tokens.issue(cur, user_id=user_id, purpose=purpose, created_by=principal.user_id)
            _token_audit(cur, actor_id=principal.user_id, actor_email=principal.email, action=action,
                         user_id=user_id, detail={"expires_at": issued.expires_at.isoformat()},
                         source_ip=source_ip)
        conn.commit()
        conn.close()
        conn = None
        vendor = bool(user.get("is_vendor"))   # the link is shown to the Anzma person asking, never mailed
        try:
            if vendor:
                pass
            elif purpose == "invite":
                mailer.send_invitation(user["email"], user.get("display_name", ""),
                                       issued.raw_token, issued.expires_at)
            else:
                mailer.send_password_reset(user["email"], user.get("display_name", ""),
                                           issued.raw_token, issued.expires_at)
        except (EmailConfigurationError, EmailDeliveryError) as exc:
            raise _email_refusal(exc) from exc
        page = "/accept-invite" if purpose == "invite" else "/reset-password"
        return {"user_id": user_id, "status": user["status"], "url": _link(page, issued.raw_token),
                "expires_at": issued.expires_at.isoformat(), "email_status": "not_sent" if vendor else "sent"}
    except IdentityRefusal:
        raise
    except account_tokens.AccountTokenError as exc:
        if conn is not None:
            conn.rollback()
        raise _account_refusal(exc) from exc
    finally:
        if conn is not None:
            conn.close()


def login(connect, *, email: Any, password: Any, source_ip: str | None, user_agent: str | None):
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            outcome = auth_service.login(cur, email=email, password=password, source_ip=source_ip,
                                         user_agent=user_agent)
        conn.commit()  # failures commit too: the failure counter, the lock and the audit row must persist
    except AuthBackendUnavailable:
        raise _refuse(503, "AUTH_UNAVAILABLE", "The sign-in service cannot reach its database. Try again shortly.")
    except Exception as exc:
        if isinstance(exc, db_error_types()):
            logger.warning("login: database error: %s", type(exc).__name__)
            raise _refuse(503, "AUTH_UNAVAILABLE",
                          "The sign-in service cannot reach its database. Try again shortly.") from exc
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if not outcome.ok:
        raise _refuse(_STATUS.get(outcome.code, 401), outcome.code, _message(outcome.code, outcome.retry_after),
                      outcome.retry_after if outcome.code == auth_service.ACCOUNT_LOCKED else None)
    return outcome


def change_password(connect, principal, *, current_password: Any, new_password: Any, source_ip: str | None) -> None:
    """Change the signed-in user's password (see auth_service.change_password). Every outcome is committed (failure counter, lock,
    audit row); a refusal is raised after the commit. Returns None on success."""
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            outcome = auth_service.change_password(cur, user_id=principal.user_id, session_id=principal.session_id,
                                                   current_password=current_password, new_password=new_password,
                                                   source_ip=source_ip)
        conn.commit()
    except AuthBackendUnavailable:
        raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.")
    except Exception as exc:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        if isinstance(exc, db_error_types()):
            logger.warning("change password: database error: %s", type(exc).__name__)
            raise _refuse(503, "AUTH_UNAVAILABLE", "The account service is unavailable. Try again shortly.") from exc
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    if outcome.ok:
        return
    if outcome.code == auth_service.ACCOUNT_LOCKED:
        raise _refuse(429, outcome.code, _message(outcome.code, outcome.retry_after), outcome.retry_after)
    if outcome.code == auth_service.PASSWORD_POLICY:
        raise _refuse(422, outcome.code, outcome.message or "The new password does not meet the policy.")
    if outcome.code == auth_service.PASSWORD_NOT_LOCAL:
        raise _refuse(403, outcome.code, "This account does not use a local password.")
    raise _refuse(403, auth_service.PASSWORD_INCORRECT, "Current password is incorrect.")


def revoke_session(connect, token: str | None, source_ip: str | None = None) -> bool:
    """Best-effort server-side sign-out. Never raises: the caller clears the cookie regardless."""
    if not auth_service.looks_like_session_token(token):
        return False
    conn = None
    try:
        conn = connect()
        with conn.cursor() as cur:
            revoked = auth_service.revoke_session(cur, token, source_ip=source_ip)
        conn.commit()
        return revoked
    except Exception as exc:
        logger.warning("logout: could not revoke the session on the server: %s", type(exc).__name__)
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
