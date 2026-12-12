# Review of the unreviewed WIP layer — 2026-12-07

**Scope:** everything changed since `5f752d5`: commits `2f60bd3` and `dfdbbcd` (both labelled "WIP snapshot (previous AI tool) … unreviewed"), commit `d7e25b4`, and the uncommitted working tree. That is 91 code and test files, roughly +12.7k / −0.9k lines.

**Method:**
1. Unit tests.
2. Integration tests on a disposable Docker stack (`anzma-wip-review-20261207`, host ports 18432 and 18081) built from a fresh database. No existing stack or database was touched.
3. Five independent read-only reviewers, one per area: identity, authorization, database/connectors, analytics/chat, and deploy/migrations.
4. Every finding marked **Verified** below was re-checked against the code by the lead reviewer. Findings marked **Reported** were found by one reviewer and not independently re-checked.

Nothing was changed, committed or migrated outside the disposable stack.

---

## 1. Test results

| Suite | Result | Notes |
|---|---|---|
| Unit (`tests/unit`, Windows, py3.11) | 626 passed / 21 failed / 1 skipped | All 21 failures are Windows-only: 14 simulator tests that need POSIX mode 700, 6 backup/restore tests that run `.sh` scripts, and 1 path-separator mismatch. Run with `ANZMA_AUTH_DISABLED=false` (see T1). |
| Fresh-install migrations | PASS | 013, both 014 files, and 015–022 all applied to an empty database. |
| Admin API (opt-in) | 7 / 7 passed | |
| Account tokens (opt-in) | 10 / 10 passed | |
| Personal access (opt-in) | 7 / 7 passed | |
| Dashboard builder (opt-in) | 2 / 2 passed | |
| Main integration suite | _see section 6_ | |

These are the previous tool's own tests. Passing them shows the code does what those tests check. It does not show they cover the problems below, and they don't: none of the high findings is caught by an existing test.

---

## 2. Must fix before any customer or pilot install

| # | Severity | Finding | Where | Status |
|---|---|---|---|---|
| **H1** | Critical | **Anyone with `users.manage` can take over any account, including the Administrator.** Password-reset and resend-invite check only that the caller holds `users.manage`. They never compare the target user's roles or scopes with the caller's, and they return the raw reset or invite link in the HTTP response. A manager scoped to one building can reset the global Administrator's password and sign in as them. A second path to the same result: `PATCH /admin/users/{id}` can change an admin's email (no check on the target), and the attacker then uses forgot-password. | `app/api/auth_api.py:134-139, 433-470`; `app/api/admin_api.py:656-722` | Verified (two reviewers). **FIXED 2026-12-07** (uncommitted): `rbac.target_within_actor` now blocks reset, resend and `PATCH` on a target holding any permission or scope the actor lacks, returning `403 USER_TARGET_PRIVILEGED` with no token issued. The new integration test failed before the fix and passes after it. Not addressed yet: returning raw links to admins (a product decision), and disable/enable/delete ignoring building scope (section 5). |
| **H2** | High | **Freshness, liveness and data-gaps leak other systems' data to users scoped to one system.** The middleware treats these routes as system-filtered, but the handlers never read `system_type`. A user scoped to (B1, CCTV) gets B1's HVAC and access-control assets, gaps, connector status and `last_error`. | `app/domain/rbac.py:248-250`; `app/api/freshness_api.py` (no `system_type` anywhere) | Verified. **FIXED 2026-12-07** (uncommitted): freshness and data-gaps now take `system_type` and filter on the asset's system in SQL. Liveness (per source, which can span systems) is denied to system-restricted users. 4 new unit tests failed before the fix and pass after it. A seeded real-DB check returned CCTV → only the CCTV asset. `docs/RBAC_ENFORCEMENT.md` had claimed this filter already existed; corrected. |
| **H3** | High | **Roles combine into more access than any single role grants.** Effective permissions and effective scopes are merged across all of a user's roles independently. So "Security" (`alerts.view` on ACCESS_CONTROL/CCTV) plus "Executive" (all systems, no `alerts.view`) can read HVAC and fire alerts. | `app/domain/rbac.py:78-99` | Verified. **FIXED 2026-12-07** (uncommitted): `load_authorization` keeps a per-permission scope map, and `Authorization.for_permissions` narrows to the roles granting a permission. Applied in the HTTP middleware (per route permission), the Socket.IO alert check (`alerts.view`) and dashboard widget checks (per widget permission). 3 new unit tests failed before the fix and pass after it, including a middleware test where an unfiltered `/alerts` request reached the handler. Seeded Security + Executive on a real DB copy: HVAC alerts were allowed before the fix and are denied after it. Separate pre-existing quirk, not changed: `rbac.py:248` refuses any explicit `system_type` outside the user's named systems, even when another role grants all systems. |
| **H4** | High | **The `Secure` cookie flag can be silently dropped in production.** The startup check accepts `ANZMA_COOKIE_SECURE` = 1/true/yes/on, but the code that sets the cookie accepts only the literal `true`. With `=1`, production validation passes and session cookies go out without `Secure`. | `app/security.py:55`; `app/api/auth_api.py:122`; `app/main.py:334` | Verified. **FIXED 2026-12-07** (uncommitted): `security.env_flag` / `security.cookie_secure` is now the only parser, used by startup validation, login, `/auth/session` and logout. A new test (true/1/yes/on/TRUE/" true ") failed before the fix and passes after it, including the real `/auth/session` Set-Cookie header. `.env.example` documents the accepted values. |
| **H5** | High | **The first install fails.** The `db` healthcheck runs `pg_isready` without `-h`, so it probes the unix socket. That passes while Postgres is still running its first-time setup on a temporary server. `migrate` then hits "connection refused" during the restart, has no retry and `restart: "no"`, so `api` never starts. Reproduced twice in this review. | `deploy/compose/docker-compose.yml:25-29` | Verified (reproduced). **FIXED 2026-12-07 (uncommitted):** healthcheck now probes TCP (`-h 127.0.0.1`) with a 120s start period; `scripts/apply_migrations.py` retries the connection for up to `ANZMA_MIGRATE_CONNECT_TIMEOUT_SECONDS` (default 90). Unit tests added. Fresh-install proof in a throwaway stack: db healthy only after init, migrate ran once (0 restarts, exit 0, all migrations applied), api healthy. |
| **H6** | High | **Auth-disabled is blocked only when `ANZMA_ENVIRONMENT=production`, and the compose and `.env.example` defaults are `development`.** A real site started with `ANZMA_AUTH_DISABLED=true` boots with no warning: no RBAC, no audit, and every alert sent to every socket. (`install_demo.ps1` does refuse it.) | `app/security.py:52-57`; `docker-compose.yml:87`; `.env.example:15` | Reported. **FIXED 2026-12-07 (uncommitted):** startup now refuses `ANZMA_AUTH_DISABLED=true` unless `ANZMA_ENVIRONMENT=local` is set explicitly; the `development` default no longer allows it. Unit test added. |

## 3. Product-rule breaks (CEO v0.2 rules)

| # | Severity | Finding | Where | Status |
|---|---|---|---|---|
| **P1** | High | **Chat always claims grounding.** Every `chat_facts` answer hard-codes `grounding.passed = True` and `data_sufficient = True`, even when its own text says there isn't enough data. The module describes itself as "fixed answers for the six demo questions", so it is demo scaffolding running inside the real chat path. | `app/api/chat_facts.py:59-62` | Verified |
| **P2** | High | **Chat and dashboard disagree, and there is no single owner for each rule.** "Critical alerts" counts `event_records` in `chat_facts`, the `alerts` table in `chat_lite`, and alerts plus events in equipment health. `chat_lite` also runs its own raw SQL (camera, alert count, metric latest, HVAC fallback) without a typed tool, envelope or evidence. | `chat_facts.py:37, 256-264`; `chat_lite.py:261-298, 331+` | Reported (one example checked) |
| **P3** | High | **Equipment health has no result envelope.** It returns no `result_id`, evidence refs, `complete` flag or limitations. Separately, `canonical.py` mints a new random `result_id` on every call. | `app/services/analytics/use_case.py:101-163`; `canonical.py:132` | Verified (no `result_id` or evidence in `use_case.py`) |
| **P4** | High | **"Now" means the newest stored record, not the wall clock.** If ingestion stops, equipment health and chat keep reporting "Operational" for the last window, with no staleness warning. | `app/repositories/equipment_health_pg.py:39` | Verified |
| **P5** | Medium | **Silence is treated as offline.** A camera that never sent `camera_online` is reported offline even while it sends heartbeats. Any question containing "offline" is routed to the camera answer. | `app/api/chat_lite.py:282-283, 978` | Verified (SQL) |
| **P6** | Medium | **"Active critical" double-counts.** A point event plus its open alert counts as 2, and a point-in-time `door_forced` is labelled "active". | `equipment_health_pg.py:111-112`; `use_case.py:150-151` | Reported |
| **P7** | Medium | **No personnel gate in the live permission model.** The personnel category exists only in the legacy `authorization.py`, which chat never calls. No person data is exposed today; a future person-level tool would be gated only by `chat.use` or `analytics.run`. | `app/domain/authorization.py:88`; `app/domain/rbac.py` | Reported |

Still holding: the model never runs SQL it writes, `ACCESS_GRANTED` is never treated as door-open, and the door and offline tool answers carry evidence, limitations and "cannot compute".

## 4. Architecture decisions needed from the team

| # | Decision | Why |
|---|---|---|
| **D1** | **One identity system.** Migration 016 (`app_users` / `app_sessions`, UUID ids, `managed_auth_api.py`, CSRF) is created in the database but not wired into the app. Migration 017 (`users`, BIGINT ids, `auth_api.py`) is live. Migration 022's connector audit FKs point to `app_users`, so connector actions can never record the real user; `_user_id` casts an int to a UUID, giving NULL. | Keep one model, drop or migrate the other, and fix the 022 FKs. If `managed_auth_api` were mounted as it stands, `/auth/bootstrap` would let anyone holding the shared service token create a global admin. |
| **D2** | **One permission model.** The live model is `rbac.py` (017). The connector code uses the legacy `authorization.py` (`connectors.manage`, `principal.grants`). | Test-connection crashes for every signed-in user: `principal.grants` doesn't exist (`connector_setup_api.py:87`). It fails closed, so this is a broken feature, not a leak. |
| **D3** | **The connector-management API is never mounted, but the setup page calls it.** `connector_management_api.py` and the sync worker are not imported anywhere, so register, discover, map and sync in `setup.html` all return 404. | Keep it off until the following are fixed: auth is skipped when there is no principal (`if principal is not None and …`); the master key and plaintext tokens are sent to Postgres as SQL parameters (they leak into server logs on a decrypt error; encrypt in the app instead); sync windows are unbounded; discovery and sync are not audited. |
| **D4** | **Migration numbering.** There are two `014_*` files (they apply alphabetically). `017_connector_management` was renamed to 022; it is harmless on fresh installs, but dev databases keep an orphan ledger row. | Renumber before any customer runs them, and add a CI check that rejects duplicate numeric prefixes. |

## 5. Medium and low findings (fix in normal work)

**Authentication and access**
- Account lockout after 5 failures lets anyone lock the Administrator out indefinitely. The different 429 reply also reveals which emails exist. (`auth_service.py:162-183`, reported)
- Login rate limiting is in-memory per process and keyed by client IP. Behind a proxy every user shares one bucket. 40 parallel scrypt logins use about 1 GB of RAM. (reported)
- No CSRF token on cookie-authenticated mutations; `SameSite=Strict` only. (reported)
- An admin-issued reset converts SSO users to local passwords, bypassing the identity provider's MFA. (`account_tokens.py:102`, reported)
- Role editing can widen a role beyond the editor's own scope. (`admin_api.py:310-337`, reported)
- User admin ignores building scope: a B1 manager can list, disable or delete users anywhere. (reported)
- Changing a user's roles silently drops their personal role. (`admin_api.py:724`, reported)
- Last-admin protection ignores `expires_at`. (reported)
- Outcomes of incident ack/resolve, events, alerts and layout saves are not audited; only "access granted" is. (reported)
- `/docs`, `/redoc` and `/openapi.json` are public. (reported)
- Invite `expires_at` has no upper bound. (reported)
- Forgot-password can flood a victim's inbox. (reported)
- The browser has no email/password sign-in page. `auth.js` only takes a bearer token, so "you can now sign in" points to a UI that doesn't exist. (reported)

**Operations**
- Socket.IO opens one database connection per socket per alert. (reported)
- The model call has a 120s timeout with no breaker. When Ollama hangs, every door or offline question waits about 2 minutes, and the fallback answer doesn't tell the user the model was unavailable. (reported)
- `ollama/ollama:latest`, `postgres:16` and `python:3.11-slim` are not pinned. (verified)
- Weak compose defaults: `ANZMA_COOKIE_SECURE=false`, `ANZMA_LEGACY_TOKEN_ENABLED=true`, `ANZMA_ENVIRONMENT=development`. Add a production checklist. (reported)
- The reference connector has no response-size cap, and its timeout is per read, not per request. (reported)
- Dashboard `get_layout` returns a 500 if a stored layout no longer validates. (reported)

**Tests and hygiene**
- **T1:** `app.main` calls `load_dotenv()`, so a developer's local `.env` (`ANZMA_AUTH_DISABLED=true`) leaks into tests. Two auth tests fail, and others can pass for the wrong reason. (verified)
- A test leaves a connection "idle in transaction" in `anzma_integrity_test` for the whole run. (observed)
- The admin test leaves an unclosed stream (ResourceWarning). (observed)
- `scripts/verify_017.sql` is still marked DRAFT. (reported)

## What is solid
- **Passwords:** scrypt (N=2^15), constant-time comparison, and a dummy hash for unknown users.
- **Sessions:** 256-bit tokens stored only as SHA-256, 8-hour absolute expiry, rechecked on every request, revoked on logout and reset.
- **Invite and reset tokens:** single use, hashed, expiring, carried in the URL fragment. Email links are built from `FRONTEND_URL`, not the Host header.
- **RBAC basics:** unknown routes fail closed, permissions are re-read every request, record lookups return 404 when out of scope, and assigning roles, personal access or invites can't escalate. Database triggers protect the Administrator role and audit permission changes.
- **Dashboard builder:** per-user isolation, and widgets are re-filtered against the user's current scope on load.
- **`database_api.py`:** all queries use bound parameters, and there is no arbitrary or model-written SQL.
- **Connectors:** read-only toward field systems. Outbound requests go only to an exact allow-list of approved origins, with no redirects and TLS verified.
- **Migrations 016–022:** additive and idempotent.
- **Deployment:** ports bind to 127.0.0.1, required secrets use `:?`, and the API runs as a non-root user.

## 6. Main integration suite

`python -m unittest discover -s tests/integration`, run inside the disposable API container.

**Result:** 120 tests in 2,569 s. **67 passed, 48 skipped, 5 errors, 0 assertion failures.**

**Skipped (48):** opt-in suites whose enable switch was not set in this run. The four WIP opt-in groups were then run separately (section 1): 26 of 26 passed.

**Errors (5): environment guards, not code failures.**
| Test | Why it refused to run | Status |
|---|---|---|
| `test_freshness_gaps`, `test_freshness_job`, `test_source_liveness` | Hard-coded to a Postgres at `127.0.0.1:25443`, with a named `anzma_e3_*`, `anzma_e4a_*` or `anzma_e4b_*` database. These tests predate the WIP layer; the same guard errors appear in `docs/checkpoints/evidence-task0-task1-close-2026-11-29/`. Port 25443 is outside the 18000–19999 range allowed by `docs/INCIDENTS.md`, so they were not forced. | BLOCKED (environment) |
| `test_multibuilding_g4` (WIP-modified) | Runs only inside the project `anzma-g4-proof-final-20261123-1542`. | BLOCKED (environment) |
| `test_freshness_api` | Environment guard: needs a disposable `anzma_e5_*` database on 127.0.0.1:25443 (pre-WIP E5 setup, outside the allowed port range). Confirmed in the full-log rerun. | Not a code failure |

Also BLOCKED by design: `test_chat_consistency` and `test_multibuilding_g4` need a real user session token, and `test_g1_connected_chat` needs a Core URL and operator token.
