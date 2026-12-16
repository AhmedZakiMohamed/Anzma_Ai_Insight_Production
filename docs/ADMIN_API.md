# Administration API

The authenticated administrator routes manage the database-backed roles, users, and append-only audit log. They use the existing per-request RBAC middleware: permissions and scopes are reloaded for each request, so committed changes take effect on the next request. This API uses the operator session/bearer authentication, never ingestion source keys.

## Permissions and scopes

`GET /admin/permissions` returns the fixed 17-code catalogue from `permissions`. Role updates accept only codes from this catalogue. A role manager can grant only permissions and building/system scopes already held by their own effective authorization. A scope is a `(building_code, system_type_code)` pair; `null` means unrestricted on that dimension, while an empty scope list grants no data access.

`GET /admin/roles` lists roles, current permission codes/scopes, and the catalogue. `POST /admin/roles` creates a uniquely named, empty non-system role:

```json
{"name":"HVAC Read Only","description":"Optional note"}
```

`PATCH /admin/roles/{role_id}` accepts `name`, `description`, `permission_codes`, and/or `scopes`. Names are unique case-insensitively. System role names and other fields are protected; only their permission assignments may be changed (`409 SYSTEM_ROLE_PROTECTED`; this includes `scopes` on every system role, Administrator too). The Administrator role must keep `users.manage` and `roles.manage` (`409 ADMIN_CORE_PERMISSION_REQUIRED`). PostgreSQL additionally guarantees that Administrator keeps the all-data scope (migration 024: a transaction that leaves it without that row fails at commit with SQLSTATE 23514); this protects against direct SQL and has no API error code, because the API cannot change system-role scopes. `DELETE /admin/roles/{role_id}` deletes an unassigned non-system role. The database also prevents system-role deletion and protects the last Administrator.

`GET /admin/users` supports `q`, `status`, `limit` (1–200), and `offset`; `GET /admin/users/{user_id}` returns one user without credential hashes. `PATCH /admin/users/{user_id}` accepts `email`, `display_name`, `status` (`pending`, `active`, `disabled`), `expires_at`, and `role_ids`. Setting status to disabled revokes active sessions. `DELETE /admin/users/{user_id}` deletes a user unless doing so would remove the last active Administrator. User changes cannot assign permissions or scopes beyond the actor's own authority. `PATCH` on an account that holds any permission or building/system scope the actor lacks returns `403 USER_TARGET_PRIVILEGED`, so a delegated manager cannot edit (for example, change the email of) an account that outranks them.

## Current user (`GET /auth/me`)

`effective.scopes` lists the caller's scopes as `{ "building_id", "building_code", "system_type_code" }`. `building_code` is the same code the admin API uses and is `null` exactly when `building_id` is `null` (all buildings). It is display-only; authorization always uses `building_id`. (Identity contract 3.2.0, additive.)

## Typed responses (OpenAPI)

`POST /auth/change-password` (any signed-in user, no permission; body `{current_password, new_password}`, answer `200 {"status":"changed"}`, other sessions revoked, audit `auth.password_changed`) is specified in `docs/ACCOUNT_INVITATIONS.md` (Identity contract 3.3.0).

The responses of `GET /auth/me`, every `/admin/users`, `/admin/roles`, `/admin/permissions`, `/admin/scope-options`, `/admin/audit` route (including invitations and password reset) and `GET|PUT /api/v1/dashboard/layout`, `POST /api/v1/dashboard/layout/restore-default`, `GET /api/v1/dashboard/layout/default` and `/widgets` have Pydantic response models in `app/api/response_models.py`, so `/openapi.json` describes them. This changes the documentation only: the JSON, the status codes and the error envelope are byte-identical (`tests/unit/test_response_models_characterisation.py`). Models allow unknown extra fields (never dropped), mark a field required only when the code always sends it, and write datetimes with `isoformat()` (`+00:00`). Not typed: `PUT /api/v1/dashboard/layout/default/{role_id}` and the public `/auth/*` account routes (`login`, `logout`, `session`, `accept-invite`, `reset-password`, `forgot-password`).

**Secrets in responses (open decision for the owner).** `POST /admin/users/invitations` returns `invite_url`, and `POST /admin/users/{id}/invitation/resend` and `POST /admin/users/{id}/password-reset` return `url`. Each link carries the one-time account token (`#token=...`) and is returned even when the e-mail was sent. They are modelled exactly as returned; whether the API should stop returning them is a separate decision.

## Audit

`GET /admin/audit` requires `audit.view`; filters are `action`, `actor_user_id`, `target_type`, `target_id`, `occurred_after`, and `occurred_before`, with `limit` (1–200) and `offset`. The optional, repeatable `exclude_action` (up to 10 values, each 1–100 characters; unknown values are accepted) hides rows whose `action` equals any listed value, for example `?exclude_action=api.access_granted` hides the per-request access rows. `total` and `next_offset` count only the rows that remain. Absent = the same result as before; the same value in `action` and `exclude_action` returns an empty page, not an error; more than 10 values or an empty/over-long value is a 422. Nothing is recorded differently: the rows are still written, only the listing is filtered. The response is `{ "items": [...], "total": n, "limit": n, "offset": n, "next_offset": n|null }`.

Each successful role/user mutation inserts its audit row in the same database transaction. A failed mutation therefore cannot leave a success audit row, and a failed audit insert rolls the mutation back. Audit records are append-only under the existing database trigger. Passwords, password hashes, session tokens, and invitation tokens are never accepted or returned by these routes.

Errors use FastAPI's `detail` envelope with a stable `code` and safe message. Typical statuses are 401/403 for authentication/permission denial, 404 for absent records, 409 for uniqueness/protection conflicts, 422 for invalid fields/catalogue entries, and 503 if the database is unavailable.

This documents the implementation; it does not claim that the endpoints have been deployed to a running service.
