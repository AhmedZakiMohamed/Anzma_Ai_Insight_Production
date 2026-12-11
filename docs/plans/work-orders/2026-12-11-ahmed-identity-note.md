# Note for Ahmed: Identity box (step 11) and what changed in his area

DRAFT, not sent (updated 2026-12-12, step 24: sections 1 and 4 now say what step 12 removed; sections 2 and 3 not re-read). Date: 2026-12-11. Branch `boxes/structure`. From: Amr (via the orchestrator). Sources: `docs/plans/work-orders/2026-12-08-black-box-structure.md` (Log entries of 2026-12-09 to 2026-12-11), `docs/BLACK_BOX_ARCHITECTURE.md` section 2.4, `docs/RBAC_ENFORCEMENT.md`.

## 1. What step 11 did (move/wrap only, no redesign, no M5)
Your sign-in, role, token, password and mail code is the same code, now inside `app/boxes/identity/impl/`. Only the import lines of those files changed. Nothing in your logic was edited.

| Was | Is now |
|---|---|
| `app/domain/rbac.py`, `auth_service.py`, `account_tokens.py`, `passwords.py` | `app/boxes/identity/impl/<same name>.py` (`authorization.py` moved in step 11 and was then removed in step 12, see section 4) |
| `app/services/email_service.py`, `rate_limit.py` (`managed_identity.py` moved in step 11, removed in step 12) | `app/boxes/identity/impl/<same name>.py` |
| `app/security.py` (authenticators, token helpers, socket token helpers) | `app/boxes/identity/impl/security.py`; `app/security.py` keeps only the three CORS helpers |
| Auth middleware in `app/main.py` (about 210 lines incl. the scope SQL and the `audit_log` insert) | scope SQL + audit insert: `IdentityImpl.authorize_request` (`impl/box.py`); the 401/403/404/503 answers: `app/api/auth_middleware.py` |
| `main._load_socket_user_authorization`, `main._socket_alert_decision`, the Socket.IO `connect` checks | `IdentityImpl.load_socket_authorization`, `alert_delivery_decision`, `authenticate_socket` |
| `/auth/session`, `/auth/logout` in `main.py` | same code, now in `app/api/auth_api.py` |

New files: `app/boxes/identity/api.py` (the contract, version 1.0.0), `errors.py`, `impl/box.py`. `AuthBackendUnavailable` now lives in `errors.py` (same name, still a `RuntimeError`).
In step 11 the routers `auth_api.py`, `admin_api.py`, `managed_auth_api.py` stayed in `app/api/` with their SQL and imported from `app.boxes.identity.api`. Since then: `managed_auth_api.py` is deleted (step 12) and the re-export list is gone (step 22d, section 3b); `auth_api.py` and `admin_api.py` are thin routers. Route policy table, permissions, 401/403 meaning, audit rows, `/health` and `/ready` bodies are unchanged (unit and contract suites, route list test).

If you have local branches: `from app.domain import rbac` becomes `from app.boxes.identity.api import rbac` (or `.impl` in tests); `from app.security import ...` (except CORS) becomes `from app.boxes.identity.api import ...`; tests that patched `main.AUTH_DISABLED` patch `main.container.identity.auth_disabled`; `main.authenticator` becomes `app.boxes.identity.impl.security.authenticator`.

## 2. RBAC and related fixes already made on this branch (you approved 3a for #1/#2)
- **3a:** (1) an unknown building code gets 403 only for restricted users (same answer as a known building they may not see, so no existence oracle); users with all buildings get the handler's normal answer (200 with 0 items for legacy `building_code`). (2) Routes with no policy entry return 403 and write an `api.access_denied` audit row (they were 503 with no row). (3) Body selectors in `POST /chat` and `POST /api/v1/analytics/execute` follow the same no-oracle rule.
- **3b:** a user who holds one role with all systems and another with all buildings is no longer treated as all-buildings AND all-systems (`Authorization.is_unrestricted`, used in 7 places: chat gate, chat scope error, filter options, alert stream, `/alerts/run`, admin audit). All-access chat users now honour `building_code`. Chat 503s no longer carry database error text.
- **3c:** the mixed-scope liveness leak is closed (`requested_system` is route aware, `SYSTEM_FILTER_ROUTES`). Every 503 from `main.py`, `frontend_api.py`, `freshness_api.py` now returns fixed text.
- **3d:** not an RBAC change: chat answer wording (model-down note, Arabic answers, the "needs one more detail" reply no longer lists internal table names).

## 3. Behaviour changes you should know about
- **G-10, changed 503 text:** database-down responses now say `Database unavailable` (fixed text, no driver text, no credentials). A client that matched on the old text would break. Not fixed here; tell us if you know of one.
- **Mixed-scope behaviour (3b/3c):** users with several roles whose scopes combine to "all buildings" plus "all systems" through different roles lose access that the old code gave them by accident (chat unscoped path, liveness filtered by `system_type`). Please check your test accounts that have two roles.
- **G-51, database password:** `connection()` now refuses an unset or blank `PGPASSWORD` unless `ANZMA_ENVIRONMENT=local` (it used to connect with an empty password; local mode sends no password, it used to send `change-me`). A deployment on trust or peer auth must set `ANZMA_ENVIRONMENT=local` in the real process environment (a `.env` file cannot set it, and cannot switch auth off).
- **Technical role and test-connection (step 19):** `POST /api/v1/connectors/test-connection` is now permission-checked on Identity scope (building + system) and calls the connector runner over HTTP. At the previous HEAD every signed-in user hit a missing-attribute error there. A user with the Technical role (`connectors.test`, scoped) can now run a test-connection for the buildings and systems in their scope.
- **Dashboards, M1 (step 22b):** for a scoped user the open-incidents card and the incident bars on `/dashboard/overview` skip any incident that has an alert outside the user's systems or building (your `NOT EXISTS` clauses, restored; your test is back). All-access users see the same numbers as before.
- **Dashboards, tiles (step 22b):** `/dashboard/overview?system_type=X` shows a tile for every system the user may see in that building (as your code did), not only X. The KPI cards and bars still follow `system_type`.
- **G-5 (fixed, step 22b, owner decision 2026-12-11):** `/dashboard/summary` now passes the caller's authorization into the Dashboards box. A scoped user outside their scope gets 403 from the box too (the gateway already did), and a scoped (not all-access) user gets `data_start` / `data_end_exclusive` null, plus `start_time` / `end_time_exclusive` null when they did not send them (the KPIs still use the default window). All-access users and auth-off see the same output as before. `window.to` / `as_of` in overview and trends still show the global last record time (parked).

## 3b. Step 22d (2026-12-12): where your handler code lives now (no behaviour change)
Your login, logout, invitation, reset-link and admin (roles, users, access, audit) handler code moved out of `app/api/auth_api.py` and `app/api/admin_api.py`. The SQL, audit inserts, last-administrator and escalation rules, commit / rollback points, mail calls and message texts are the same lines; I replayed 79 requests against the old and the new code over a scripted connection and status, body, `Retry-After`, every SQL statement with its parameters and the commit / rollback / close sequence were identical.

| Was | Is now |
|---|---|
| handlers in `auth_api.py`: login, accept / reset, forgot-password, invitations, resend, revoke, password-reset link, logout | functions in `app/boxes/identity/impl/account_flows.py`; the route functions in `auth_api.py` only parse the request and call `IdentityAPI` |
| handlers in `admin_api.py`: permissions, roles, scope options, user access, users, delete, audit | functions in `app/boxes/identity/impl/admin.py` (same names as the routes: `list_roles`, `update_user`, ...) |
| `_error(status, code, message)` returned from inside a handler | `raise IdentityRefusal(status, code, message, retry_after)` (`errors.py`); `auth_middleware.RefusalRoute` turns it into the same JSON |
| `default_connection()` in each handler | `connect()`, an argument; the box passes `security.default_connection` (same function) |
| `request.client.host` | `source_ip` argument |
| module `router`, module limiters `login_rate_limiter` / `account_token_rate_limiter` | `auth_api.create_router(identity)` / `admin_api.create_router(identity)`; the limiters are built by the Container from `settings.rate_limit` |
| `RoleScopeInput` objects inside `_validate_scopes` | dicts `{"building_code", "system_type_code"}` (the edge converts with `model_dump()`) |

Three small things inside your bodies: the unused `rate_checked=False` branch of `_public_token_action` is gone (nothing called it); `_validate_scopes` reads `item["building_code"]` instead of `item.building_code`; the check for an empty PATCH body (`ROLE_UPDATE_EMPTY`, `USER_UPDATE_EMPTY`) is now the first line of the box function (still before the database is touched). Public names removed from `app.boxes.identity.api` (Identity 3.0.0): `auth_service`, `account_tokens`, `AccountTokenError`, `email_service`, `EmailConfigurationError`, `EmailDeliveryError`, `MailSettings`, `RateLimiter`, `RateLimitSettings`, `cookie_secure`, `db_error_types`, `default_connection`, `resolve_principal`; import the same modules from `app.boxes.identity.impl` in tests. Tests that patched `auth_api.default_connection`, `auth_api.login_rate_limiter`, `auth_api.account_token_rate_limiter`, `auth_api.email_service` or `admin_api._audit` now build `identity_box(False, None, login_limiter=..., account_link_limiter=..., connect=..., mailer=...)` and pass it to `create_router`; the audit-failure test patches `app.boxes.identity.impl.admin._audit`. Not run here: the three Postgres integration tests (`test_admin_api`, `test_account_tokens`, `test_personal_access`), please run them on your disposable database.

## 4. Still open in your area
- (done in step 22d, see 3b) Login, logout, invitation, reset and admin handlers keep their SQL in `auth_api.py` / `admin_api.py`; routers module-level.
- **G-133:** a handler that returns 403 after the middleware granted access is still audited as `api.access_granted`.
- **Step 12 (done 2026-12-11; the owner approved the drop in chat; your own confirmation is still to be asked, this note is unsent):** removed `authorization.py`, `managed_identity.py`, `managed_auth_api.py` and the `principal.grants` branches. Migration `023_drop_managed_identity_rbac.sql` drops the three foreign keys of 022 to `app_users` (the three UUID columns keep their values), then the 016 tables `app_authorization_audit`, `app_sessions`, `app_user_role_grants`, `app_roles`, `app_users`, no CASCADE, one transaction. It is not reversible without a backup: take a dump of those five tables (`scripts/backup_db.sh`) before running it on any database that is not fresh (G-158). It was applied to a fresh test database only. The `tool_runner` building check was kept on purpose (owner may still ask to remove it). Open for you: G-155 (the 016 personnel data-category gate has no Identity equivalent) and G-157 (the three 022 user columns are plain UUIDs while `Principal.user_id` is an int).
- M5, customer-made permissions and data-category scope remain your reserved slot (R3-3 extension).
