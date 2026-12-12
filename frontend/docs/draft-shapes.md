# Draft shapes (NOT verified against the backend)

Mock-first only. These are NOT part of `frontend-contract.md`. Each one is replaced by a real model when a sample arrives.
Types: `src/api/models/incident_draft.ts`. Mock: `src/mocks/incidents.ts`. Mapping: `normalizeIncidentDetail` in `src/api/normalize.ts`.

## GET /incidents/{id}  (Incidents drawer)
```ts
Incident & { alerts: Alert[] }   // list item (real shape) + the real Alert objects whose ids are in alert_ids
```
- `alerts` is the only invented field. It may hold fewer items than `alert_ids` (the screen lists every id and enriches the ones it has).
- Mock fills it from `alerts.json` (ids 9 and 8 only; ids 18225, 18236, 18247 and 7 have no sample, so they show as "Alert {id}").

## GET /incidents/{id}/evidence  (Evidence section, reuses the Alerts EvidencePanel)
```ts
AlertEvidence | null   // same shape as `evidence` in GET /alerts/{id}
```
- Mock returns the evidence of `alert_detail.json` (alert 10) only when that alert is in the incident; no sampled incident contains it, so the mock returns `null` and the panel shows its empty text.
- No explanation is assumed, so the incident drawer hides that section.

## POST /incidents/{id}/status  body `{ status: "acknowledged" | "resolved" }`
```ts
Incident   // the updated list item
```
- Errors assumed to use the contract error shape `{ detail: { code, message } }`: 403 (no permission), 409 (conflict or invalid transition).
- The screen only ever sends the next valid status (open -> acknowledged -> resolved); the mock also rejects anything else with 409.

## Other assumptions
- `building` query param is sent as the building **code** (as the dashboard does); the incident item carries the building **name**. Unconfirmed.
- Incidents carry no system type. The mock derives the system filter from the sampled alerts of each incident; the real behavior of `system_type` is unknown.
- Permission names used in mock error text (`incidents.view`, `incidents.manage`) are guesses; only `incidents.view` was given.
- The "actions disabled on 403" state is set after a status change returns 403 (there is no permission list from `/auth/me` yet).

## GET /api/v1/sources/liveness  (Freshness screen, "Source liveness" tab): items NOT verified
- Stage 2: `system_type` is no longer accepted by the backend and is not sent; the global System filter is disabled (with a tooltip) on this tab.
- Only the envelope is known (`evaluated_at`, `evaluation_age_seconds`, `snapshot_stale`, `limit`, `offset`, `total`, `next_offset`); the sample has empty `items`, so the per-item shape is UNKNOWN.
- The tab is a shell: filters (system, building), "as of", stale banner and the empty state "Per-source liveness is not available yet". No columns exist until a sample with items arrives (`RawLiveness.items` is `unknown[]`).
- Mock (`src/mocks/freshness.ts`) serves the real empty sample.

## Freshness and data gaps mock assumptions (shapes are real, behavior is assumed)
- Fixtures are the real 3-item samples (real totals were 27); the mock pages over those items. `?mock=many` duplicates them with `-COPYn` asset codes.
- Default mock serves `snapshot_stale: false` (the sample had `true`); `?mock=stale` sets `true`.
- `state_counts` assumed to ignore the `state` filter (so chips keep their numbers). `asset_code` assumed to match partially and case-insensitively; the contract does not say.
- `status` only has the documented value `open`. `system_type` is sent as the UI code (as incidents do) and is not applied by the mock (rows carry no system type). `building` is sent as the building code.
- The data-gaps envelope has no `evaluated_at` or `snapshot_stale`: the Data gaps tab shows the newest `last_evaluated_at` as "as of" and no stale banner.
- A gap has no id: its key in `?gap=` is `building|asset|record_kind|metric-or-event|gap_start`.

## Analytics
No draft response shape exists for `POST /api/v1/analytics/execute`. Response is unknown; the screen renders nothing from it (mock: pending state; real: raw data via SafeValue).

## Admin (GETs sample-verified in Stage 2; writes: request schema from OpenAPI, response not verified)
See `docs/contract-refresh.md` "Sample-verified drift". Mock fixtures for pending/disabled users, empty scopes and unknown actions are invented but use the real keys.
Source: backend code read by the backend owner, not contract samples. `frontend-contract.md` is stale for admin and is NOT updated. Mocks: `src/mocks/admin.ts`; raw types: `src/api/models/admin.ts`; mapping: end of `src/api/normalize.ts`.
Errors are `{ detail: { code, message } }`; 403 `AUTH_FORBIDDEN` when the permission is missing (permissions reload per request). Screens: `/admin/users` (users.manage), `/admin/roles` (roles.manage), `/admin/audit` (audit.view). `/auth/me` has no permissions yet, so nav shows all three and pages render ForbiddenState on 403.

**Roles**
- `GET /admin/roles` -> `{ items: Role[], count, permission_catalogue: Perm[] }`. Role = `{ role_id, name, description|null, is_system, created_at, permission_codes: string[], scopes: Scope[] }`. Perm = `{ permission_code, category, description, is_sensitive }`. The catalogue is fixed (17 codes, 8 categories); the UI never invents codes. `GET /admin/permissions` is not used.
- `POST /admin/roles { name (1-100), description? (<=500) }` creates an EMPTY non-system role; names unique ignoring case.
- `PATCH /admin/roles/{id} { name?, description?, permission_codes?, scopes? }`. System roles: only permissions editable (the UI also locks scopes).
- `DELETE /admin/roles/{id}`: unassigned, non-system roles only.
- Scope = `{ building_code|null, system_type_code|null }`. null = ALL of that dimension. An EMPTY scopes list = NO data access. System codes are DB codes (`NETWORKING`, `ACCESS_CONTROL`); labels go through `systemDbLabel` in normalize.ts.
- Escalation: a manager can grant only what they hold. The UI does not pre-hide options; a 403 is toasted and the form keeps its state.

**Users**
- `GET /admin/users?q&status&limit(1-200)&offset` -> `{ items: User[], total, limit, offset, next_offset|null }`. User = `{ user_id, email, display_name, status: pending|active|disabled, expires_at|null, created_at, last_login_at|null, roles: {role_id,name}[], can_disable, can_delete, disabled_at|null }`.
- `GET /admin/users/{id}` -> User. `GET /admin/scope-options` -> `{ buildings: {building_id, building_code, name}[], system_types: {code}[] }` (limited to the actor's own scope).
- `GET /admin/users/{id}/access` -> `{ role_ids, personal: { permission_codes, scopes }, effective: { permissions, scopes } }`. `PUT` the same path with `{ role_ids, personal }` replaces the whole set. PATCH is only for profile fields.
- `PATCH /admin/users/{id} { email?, display_name?, status?, expires_at?, role_ids? }`; `POST /admin/users/{id}/disable|enable` (no body, idempotent).
- `DELETE /admin/users/{id}` body `{ confirm_email }` (trimmed, case-insensitive) -> `{ status:"deleted", user_id, removed:{ sessions, tokens, layouts, role_assignments, personal_access:{roles,permissions,scopes} } }`. Pending/disabled only, never self. Audit history is kept.
- Invitations: `POST /admin/users/invitations { email, display_name, roles: string[] (role NAMES), expires_at? }` -> `{ user_id, status, invite_url, expires_at, email_status }`; `POST /admin/users/{id}/invitation/resend`; `DELETE /admin/users/{id}/invitation` (404 if none); `POST /admin/users/{id}/password-reset` (active only). Links in responses are SECRETS: dropped in `normalizeInvitation`, never rendered, logged, toasted or put in a URL.
- Known codes (user): USER_NOT_FOUND 404, CANNOT_MODIFY_SELF 409, LAST_ADMINISTRATOR 409, USER_MUST_BE_DISABLED_FIRST 409, ACCOUNT_ALREADY_ACTIVE 409, DELETE_CONFIRMATION_REQUIRED 422, USER_STATUS_INVALID 422, USER_ROLES_INVALID 422. All have copy in i18n (`admin.error.*`).

**Audit**
- `GET /admin/audit?action&actor_user_id&target_type&target_id&occurred_after&occurred_before&limit(1-200)&offset` -> `{ items: Entry[], total, limit, offset, next_offset|null }`, newest first. Entry = `{ audit_id, occurred_at, actor_user_id|null, actor_email|null, action, target_type, target_id, detail: object, source_ip|null }`. Append-only.
- `occurred_after` later than `occurred_before` -> 422 `AUDIT_FILTER_INVALID` (also validated client-side). The URL keeps `after`/`before` as local `YYYY-MM-DD`; the request sends ISO instants (start and end of those local days).
- Known actions: role.created/updated/deleted, user.updated/disabled/enabled/deleted/access_updated, auth.invite_created/resent/revoked/accepted, auth.password_reset_link_created/requested, auth.password_reset. The list is open; unknown actions render as the plain code.

**Real admin error codes (from the backend owner; all mapped to `admin.error.*` copy, unknown codes show the server message)**
- Roles: ADMIN_CONFLICT 409 (role name taken or another unique conflict; also used by the mock for a duplicate invite email), SYSTEM_ROLE_PROTECTED 409, ROLE_IN_USE 409, PERMISSION_ESCALATION 403, ROLE_SCOPE_ESCALATION 403, ROLE_SCOPE_INVALID 422, PERMISSION_CATALOG_INVALID 422, ROLE_NAME_INVALID 422, ROLE_NOT_FOUND 404, ROLE_UPDATE_EMPTY 422.
- Users: USER_UPDATE_EMPTY 422, USER_EMAIL_INVALID 422, USER_DISPLAY_NAME_INVALID 422, PERSONAL_ROLE_ASSIGNMENT 409, LAST_ADMINISTRATOR 409 (also from saving a user's access when it removes the Administrator role).
- Service: ADMIN_DATABASE_UNAVAILABLE 503.
- `?mock=escalate` answers PERMISSION_ESCALATION (granting roles.manage / users.manage) and ROLE_SCOPE_ESCALATION (an all-data scope). Both are 403, so Save stays off until the draft changes.

**Documented but NOT verified (invitations)**
- ACCOUNT_ALREADY_ACTIVE 409 (resend on an active account); email failure on invite = 503 (code unknown; the UI keys off the status only); revoke with no invitation = 404 (code unknown, server message is shown). `email_status === "sent"` means the email went out; anything else shows "User invited, email not confirmed". A 503 on invite means the pending user already exists (no body to read the id from).

**Other assumptions**
- PATCH `expires_at: null` probably does NOT clear the expiry (backend default None = not provided). The UI does not offer "clear expiry": an empty field is never sent and snaps back to the saved date on blur.
- No by-id endpoint for roles or audit entries: the drawers read the entry from the loaded list (`?role=ID`, `?audit=ID`).


## Dashboard builder (GET widgets/layout/default sample-verified; PUT/POST response not verified)
Source: backend code read by the backend owner. No sample exists; nothing here is in frontend-contract.md. Mock: `src/mocks/dashboardBuilder.ts`.
Switches (`?mock=`): ok (default) | slow | error | empty | limited | forbidden | invalid | unavailable | unknown (extra: adds a widget_id this app does not know).

**Endpoints (all under `/api/v1/dashboard`)**
- `GET /widgets` -> `{ widgets: { widget_id, title, required_permission, scopes: { building_id|null, building_code|null, system_type|null }[] }[] }` (only widgets the user may use; any authenticated user).
- `GET /layout` -> `{ layout, source: "user" | "role_default" }`. `GET /layout/default` -> `{ layout }` (merged role defaults; not used yet).
- `PUT /layout` (dashboard.customize), body = layout -> `{ layout, source: "user" }`.
- `POST /layout/restore-default` (dashboard.customize, no body) deletes the custom layout -> `{ layout, source: "role_default" }`.
- `PUT /layout/default/{role_id}` (roles.manage): out of scope for v1 (no GET for a role's default).

**Layout** = `{ version: 1, theme: "system"|"light"|"dark", widgets: Widget[] (max 50) }`.
**Widget** = `{ widget_id, x 0-11, y 0-1000, w 1-12, h 1-20, config: { building_code?, system_type?, hours? } }`; extra fields are rejected.
- Server rules: 12 columns, x+w <= 12, no overlap, no duplicate widget_id, hours in 6|12|24|48|168, building/system must exist and be inside the user's scope.
- System codes: send DB codes (NETWORKING, ACCESS_CONTROL, CCTV); the server canonicalizes aliases (NETWORK, ACCESS). The client keeps `config.systemCode` as the server sent it and maps labels through `normalize.ts`.
- Allowlist (permission): overview, trends (dashboard.view); equipment_health (equipment.view); alerts (alerts.view); incidents (incidents.view); freshness, source_liveness, data_gaps (sources.view); chat (chat.use); analytics (analytics.run). chat and analytics only support system_type ACCESS_CONTROL, NETWORKING, CCTV.
- No saved layout: every available widget in 2 columns (w=6, h=4).
- GET /layout silently drops widgets the user may no longer use: the client tolerates a layout shorter than what it saved.
- `theme` belongs to the ThemeToggle: carried through unchanged, never edited here.
- Unknown widget_id: "Unsupported widget" card, kept in the layout, sent back on save.

**Scope rule (allows_scope, from the backend owner)**: a widget's catalogue `scopes` are PAIRS `(building, system)`, null = any. A config choice (building B or none, system S or none) is allowed iff SOME pair (b, s) satisfies `(b is null OR B is set and b == B) AND (s is null OR S is set and s == S)`; choosing neither is always allowed. So building-only needs a pair with s = null (or b = null); system-only needs a pair with b = null (or s = null). Implemented once in `components/dashboard/scopeRule.ts` and used by the settings popover (building options = B with (B, none) allowed, "any building" only if (none, current system) is allowed; system options = S with (current building, S) allowed; a change that invalidates the other key resets it to the dashboard filter) and by the mock's save validation. `?mock=scoped` serves pair scopes to exercise it.

**Errors**: plain STRING `detail` (`{ detail: "Dashboard widgets may not overlap." }`); 422 may be an array of `{loc, msg, type}`. `parseApiError` turns all three detail forms into one `ApiError`. No codes: mapped by status in `api/dashboardErrors.ts` (403 not permitted, 422 invalid layout with the server sentence, 503 storage unavailable).

**Assumptions the frontend made (ask the backend)**
- ANSWERED by the backend owner: the server accepts hours, building_code and system_type on ANY widget; only chat and analytics reject system_type outside ACCESS_CONTROL, NETWORKING, CCTV. Which keys the UI exposes is a client choice: `supportsConfig` in `features/overview/widgets.ts` is per key, derived from what each widget's hook accepts (alerts: system; incidents, freshness, data_gaps, source_liveness: building + system; equipment, overview, trends: all three; chat: hours + building; chat and analytics system picker limited to ACCESS_CONTROL, NETWORKING, CCTV). Settings a widget cannot use are ignored even if stored.
- ANSWERED: PUT rejects ids outside its own allowlist (422); every id GET returns is known to the server, so sending an "Unsupported widget" back unchanged is safe. (The mock's `?mock=unknown` accepts `future_widget` to exercise this.)
- ANSWERED: `theme` is stored only. The ThemeToggle wins in v1; the layout's theme is carried and sent back unchanged, never applied.
- 422 body from Pydantic: `[{ type, loc, msg, input, ctx }]`. `parseApiError` shows `loc` (without "body", e.g. "widgets 2 x") plus `msg`, first 3 items; `input` and `ctx` are never read. `?mock=invalid` returns this shape for an out-of-range x through the real parser.
- Open: the chat hook (POST /chat) takes building and hours but no system, so a chat widget's system setting is stored but has no effect today.

## GET /auth/me: `enabledModules` (per-installation module switches)
DRAFT, not verified with the backend. Constants: `src/lib/modules.ts` (TODO: align ids). Only `useModules()` reads it.
- `enabledModules?: string[] | null` on /auth/me. Absent or null: every module enabled (today). Array: exactly those switchable modules are enabled; `[]` = none of them. Unknown ids are ignored.
- Switchable ids: alerts, incidents, equipment, freshness, chat, analytics, connectors. Always on: overview, auth and account pages, admin users/roles/audit, 404.
- UI: nav items with a disabled module are hidden (group heading hidden when empty); a direct visit or refresh of a disabled route shows ModuleDisabledState (after /auth/me resolves).
- **Backend requirement:** the backend must also reject requests for disabled modules. Hiding in the UI is not security.
- Dev mock: `?mock_modules=alerts,chat` overrides it (mock mode only, kept in sessionStorage, read on page load); `?mock_modules=` clears it. A "Modules: ..." note shows next to the "Mock data" badge.

## POST /auth/change-password  (Account page): DRAFT
Body `{ current_password, new_password }`. Success body unknown (nothing reads it).
- Errors (contract error shape `{ detail: { code, message } }`): `AUTH_INVALID_CREDENTIALS` (assumed 401; shown on the current-password field as "Current password is incorrect"), 422 `AUTH_PASSWORD_POLICY` (server message shown on the new-password field), 429 `AUTH_RATE_LIMITED` with `Retry-After` (submit disabled for that long).
- `client.ts` exempts this path from the 401 -> `/login` redirect, so a wrong current password stays a form error. If the backend uses another status, update that exemption.
- Backend requirements: verify the current password; revoke the user's other sessions; write an audit event; rate limit; same password policy as reset.
- The UI does NOT say other devices were signed out until the backend confirms it.
- Client checks (convenience only): current required, new >= 12 characters, confirmation matches.
- Secondary link "Forgot your current password?" calls the EXISTING `POST /auth/forgot-password` with the user's own email from `/auth/me`; same generic success text and resend cooldown as the public page.

## GET /auth/me optional fields (Account page): DRAFT
- `auth_provider?: string | null`: anything other than `"local"` replaces the form with "Your password is managed by your organization". Absent means local.
- `roles?: string[] | null`: role names; the Profile section shows them only when present (not returned today).

## Account mocks
`/account?mock=success` (default) | `wrong` | `policy` | `ratelimit` | `slow` | `managed` (reload after changing). Applies to change-password and, for `ratelimit`/`slow`, forgot-password.

## Analytics result and client-side export (Reports): DRAFT, UNVERIFIED, MOCK-ONLY
There is still NO verified `POST /api/v1/analytics/execute` response sample. This shape is invented so Export can be built and tested; it is NOT the backend response and is not in `frontend-contract.md`. Replace it (models, `normalizeDraftAnalyticsResult`, `src/mocks/analytics.ts`, export builder) when a real sample arrives.
- Draft body (`RawDraftAnalyticsResult`, `src/api/models/analytics.ts`): `{ columns: [{ key, label, type: "string"|"number"|"datetime" }], rows: [{ [key]: string|number|null }], as_of (ISO UTC), result_id?, calculation_version?, limitations?: string[], data_gaps?: string[] }`. Normalized to `AnalyticsResult` in `normalize.ts`.
- Only mock mode produces it. Against the real backend the response stays `raw: unknown`, no table is drawn and Export is disabled ("no result").
- Mock switches (reload): `?mock=many` (12,000 rows, above `MAX_EXPORT_ROWS`), plus the existing `error | slow | forbidden`.

**Export is INTERIM, client-side and NOT audited.** `src/lib/export/` builds one neutral `{ title, meta, columns, rows }` from the displayed result and writes Excel (`write-excel-file`, lazy-loaded), JSON, and PDF (browser print dialog over a print-only view). Nothing is recorded server-side.
- Backend should provide an audited export (an endpoint or an audit event for every export) and a server-side PDF if branded PDFs are required.
- Rows are capped at `MAX_EXPORT_ROWS` (10,000) with a confirm dialog; the file's meta states how many rows were omitted.
- Permission: a `reports.export` permission is assumed. TODO: pass `canExport` to `ExportMenu` once `/auth/me` exposes permissions (`undefined` = unknown = enabled). The backend must enforce it.
- Excel timestamps are written as UTC text with "(UTC)" in the header; all text cells are explicit string cells, never formulas.
