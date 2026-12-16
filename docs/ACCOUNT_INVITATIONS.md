# Account invitations and administrator-issued password resets

This feature uses local accounts and the roles/permissions already stored by migration 017. Administrator invitations and reset links are sent through the configurable SMTP service. Self-service reset requests use a generic response and send mail only for eligible local accounts.

## Database and migration

Migration `019_account_tokens.sql` adds `account_tokens`; migration 018 is already present for server-side sessions, so this feature does not edit or reuse it. A token row stores only the lowercase SHA-256 hex digest, its user and purpose, creation/expiry/use/revocation timestamps, and the issuing user. A partial unique index permits only one unused, unrevoked invitation per user. Reissuing an invitation or reset link revokes the older unused link in the same transaction. No existing user or historical record is rewritten.

For a pre-existing database, first back up and verify the intended database. Apply pending migrations from the API container:

```sh
docker compose --env-file .env -p <project> -f deploy/compose/docker-compose.yml exec -T api python scripts/apply_migrations.py
```

The runner applies every pending additive migration in order; check `--dry-run` first and stop if unexpected versions are pending. For a fresh database, the same runner applies migration 019 after the earlier migrations. **Do not run this against a shared/live database without the operator's explicit change window.**

## Lifetimes and token handling

Tokens use 32 random bytes (256 bits), URL-safe encoded, and are accepted once. Invitation lifetime defaults to 72 hours and can be set with `ANZMA_INVITATION_TOKEN_HOURS` (1–720; the legacy `ANZMA_ACCOUNT_TOKEN_HOURS` remains a fallback). A create-invitation request may provide an explicit future `expires_at` in ISO-8601 with a timezone. Password-reset lifetime defaults to 30 minutes and is configurable with `ANZMA_PASSWORD_RESET_TOKEN_MINUTES` (1–1440). The raw token is never stored or written to audit/application logs; only a SHA-256 digest is stored. The URL places the token after `#`, so browsers do not send it in the HTTP request path or referrer. The page removes the fragment from browser history before submitting the token in a JSON POST body. Serve the application over HTTPS when links leave a local test environment.

Invitation acceptance, password-reset request, and password-reset submission share an in-memory per-process IP token bucket (10 requests/minute, burst capacity 5); a rejected request returns HTTP 429 with `Retry-After`. This is not a shared limit across multiple API processes.

## API contracts

All admin endpoints require an authenticated user with `users.manage`. The server checks the permissions of every requested role against the administrator's effective permissions; the `Administrator` role can be assigned only by an actor who already has its permissions. Role names refer to existing database roles.

### Create invitation

`POST /admin/users/invitations`

```json
{
  "email": "security@example.test",
  "display_name": "Security Operator",
  "roles": ["Security"],
  "expires_at": "2026-12-05T12:00:00Z"
}
```

`expires_at` is optional; omission uses the configured default. A new user is created as `pending`, with no password hash, and the roles and token are inserted atomically. The invitation is emailed after commit. The invited roles carry their existing building/system scopes; an administrator cannot assign roles whose permissions or scopes exceed their own. Existing accounts are not invited again; active addresses return `409 ACCOUNT_ALREADY_ACTIVE`. Success (`200`) returns `user_id`, `status`, `invite_url` and `expires_at` for compatibility, plus `email_status: sent`. Unknown roles return 422; permission/scope escalation returns 403. If email delivery fails, the pending account and token remain; the endpoint returns 503, and an administrator can retry through the resend endpoint after correcting mail configuration.

### Resend, revoke, and reset

- `POST /admin/users/{user_id}/invitation/resend` issues and emails a new invite, revoking the prior unused invitation.
- `DELETE /admin/users/{user_id}/invitation` revokes the unused invitation; success is `200`, absent invitation is `404`.
- `POST /admin/users/{user_id}/password-reset` issues and emails a reset link only for an active user and revokes the prior unused reset link. Success returns a relative `/reset-password#token=...` URL and expiry for compatibility.
- Resend and password-reset require the actor to already hold every permission and building/system scope of the target account (any status). Otherwise they return `403 USER_TARGET_PRIVILEGED` and issue no token, so a delegated user manager cannot obtain a link for an account that outranks them.

The administrator responses retain a one-time link for compatibility with the existing API. Treat it as a secret: do not paste it into tickets, chat, shell history, or logs. The email is sent through the configured SMTP transport.

### Self-service forgot password

`POST /auth/forgot-password` accepts `{"email":"user@example.com"}`. It returns HTTP 202 with the same body for unknown, pending, disabled, expired, SSO-only, and eligible accounts. It issues mail only for active, non-expired local-password accounts. The raw token is not returned by this endpoint. Mail settings are checked before account lookup; absent/invalid settings return a generic 503 for all addresses. SMTP delivery runs after the response; a delivery failure is logged without including the address, token, or URL, and the public reply does not claim that a message was delivered.

### Accept or reset

`POST /auth/accept-invite` and `POST /auth/reset-password` are public, rate-limited JSON endpoints:

```json
{"token": "<one-time token from the fragment>", "password": "<new password>"}
```

Success is `200 {"status":"completed"}`. Invalid, expired, revoked, consumed, or wrong-purpose links return a generic `400` response. Password policy failures return `422 AUTH_PASSWORD_POLICY` without echoing the submitted password. Invite acceptance sets the password, changes `pending` to `active`, consumes the token, and writes audit data in one database transaction. Reset changes the password, consumes the token, revokes active sessions, and audits in one transaction. A used token cannot be replayed.

### Change your own password (signed-in user)

`POST /auth/change-password` (Identity contract 3.3.0). Any signed-in user may call it; there is no permission to grant (it is in the RBAC route table with no permission, like `GET /auth/me`, and is not a public path, so the session must be valid). A service credential gets `403 AUTH_FORBIDDEN`.

```json
{"current_password": "<current>", "new_password": "<new, 12+ characters>"}
```

Success is `200 {"status":"changed"}`: the new hash is stored, **every other session of the user is revoked and the session that made the call stays signed in**, and `auth.password_changed` is audited. Refusals use the usual `{"detail": {"code", "message"}}` body:

| Status | Code | When |
|---|---|---|
| 403 | `AUTH_CURRENT_PASSWORD_INCORRECT` | The current password does not match. It counts as one failed attempt in the same counter and lock as sign-in (`failed_login_count`, `locked_until`; 5 failures lock for 15 minutes by default). Nothing else is revealed: the answer is the same whatever the new password is. Deliberately **not 401**, so a client never mistakes it for an expired session (a 401 signs the user out). |
| 429 | `AUTH_ACCOUNT_LOCKED` + `Retry-After` | The account is locked (by sign-in or by this route); the password is not checked while locked. |
| 429 | `AUTH_RATE_LIMITED` + `Retry-After` | The per-address limit of sign-in (the same limiter) is exceeded. |
| 422 | `AUTH_PASSWORD_POLICY` | The new password fails the shared policy (minimum 12 characters, at most 256, not the email address) or equals the current password. Checked after the current password, so it never counts as a failed attempt. |
| 403 | `AUTH_PASSWORD_NOT_LOCAL` | The account has no local password (single sign-on). |
| 400 / 413 | `AUTH_REQUEST_INVALID` / `AUTH_REQUEST_TOO_LARGE` | Body is not a JSON object / larger than 8192 bytes. |
| 403 | `AUTH_FORBIDDEN` | No signed-in user account (service credential, or authentication disabled). |
| 503 | `AUTH_UNAVAILABLE` | The database is unreachable. |

Passwords are read only from the body, never logged, audited or echoed. CSRF: the session cookie is `SameSite=Strict` and the route needs the current password, which a cross-site request cannot know.

## Audit events

The append-only `audit_log` records `auth.invite_created`, `auth.invite_resent`, `auth.invite_revoked`, `auth.password_reset_link_created`, `auth.password_reset_requested`, `auth.invite_accepted`, `auth.password_reset`, and, for a signed-in user changing their own password, `auth.password_changed` (detail `{"other_sessions_revoked": n}`) and `auth.password_change_failed` (detail `{"reason": "bad_current_password"}`; the fifth wrong current password also writes `auth.account_locked`, as in sign-in). It stores actor/target identity and non-secret metadata such as role names or expiry; it never stores the raw token, token hash, or password. Creation, acceptance, and credential updates commit together with their audit record. A successful reset revokes all other outstanding reset links and the user's active sessions.

## SMTP configuration

The application starts in development/test without SMTP settings. A send attempt validates settings and returns a clear safe error when configuration is incomplete; the API never reports an administrator email as sent after SMTP rejects it. Configure these values in a protected deployment environment file or secret manager, not in Git:

| Variable | Meaning |
|---|---|
| `MAIL_PROVIDER` | `smtp` (only configured provider currently) |
| `MAIL_HOST`, `MAIL_PORT` | SMTP server and port |
| `MAIL_USERNAME`, `MAIL_PASSWORD` | Optional together when the relay requires authentication |
| `MAIL_SECURITY` | `starttls` (default) or implicit `ssl`/`tls`; certificate verification stays enabled |
| `MAIL_FROM_EMAIL`, `MAIL_FROM_NAME` | Verified sender address and display name |
| `MAIL_TIMEOUT_SECONDS` | SMTP timeout, default 15 |
| `FRONTEND_URL` | Public http(s) origin used to build account links; production requires https |
| `INVITATION_ACCEPT_PATH`, `PASSWORD_RESET_PATH` | Link paths; defaults `/accept-invitation` and `/reset-password` |

The API container receives these values from Compose. Copy `deploy/examples/.env.example` to a protected `.env`, fill the values supplied by IT, then recreate the API with `docker compose --env-file .env -p <project> -f deploy/compose/docker-compose.yml up -d --build api`. Use a real test mailbox you control to verify delivery; no real provider credentials were used by the automated tests.
