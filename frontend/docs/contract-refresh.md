# Contract refresh (OpenAPI 44 -> 53 paths)

Source: `contract/openapi.json` (was `openapi.new.json`), `src/api/types.ts` regenerated with `npm run gen:api`.

## Analytics sample-verified drift
Samples (local, NOT redacted, never copied into code/docs/mocks): `contract/samples/real/analytics_doors.json`, `analytics_offline.json`, `analytics_empty.json` (an empty `devices.offline_frequency`). Only shapes are recorded here.

**Real envelope** (POST /api/v1/analytics/execute, 200): `result_id` string, `tool` string, `parameters` object, `generated_at` string (ISO, fractional seconds), `trace_id` string, `query_version` string, `status` string (sample: `PARTIAL`), `quality` string (sample: `SOURCE_RECORDS`), `complete` **null** in every sample, `completeness` string (sample: `UNKNOWN`), `truncated` boolean, `columns` `[{key, type}]` (types seen: `string`, `integer`, `datetime`, `array`), `rows` object[], `total_rows` integer, `limitations` string[]. `parameters`: `start_date`, `end_date` (YYYY-MM-DD), `building_code` (string or null), plus `after_local` (HH:MM:SS) for doors.after_hours or `systems` (DB codes, string[]) for devices.offline_frequency.
Extra keys, ignored (tolerated): `data_as_of` (null), `source_ids`, `canonical_source_ids`, `canonical_query_version`, `canonical_result_ids`, `canonical_complete` (bool), `canonical_columns`, `limitation_codes`, `limitation_details` ([{code, message, details}]), and per row `canonical_values`, `asset_code`.
- doors.after_hours columns: building_code, door, location, observed_at_local (datetime), timezone, evidence_refs (array). **The doors sample had 0 rows**: columns are verified, row cell values are not.
- devices.offline_frequency columns: building_code, device, offline_incidents (integer), evidence_refs (array). Row keys seen: building_code, asset_code, device, offline_incidents, evidence_refs, canonical_values. evidence_refs item keys: event_id, source_event_id, source_code (plus event_type, id, kind, observed_at, ignored).
- Empty result: 200, `rows: []`, `total_rows: 0`, `limitations` still present.

**Drift vs the previous code** (all of it was the invented DRAFT, mock-only):
1. Draft had `as_of`, `calculation_version`, `data_gaps`, column `label`, column type `number`. Real: no `as_of`/`data_as_of` is null (the "as of" stamp is gone), `query_version`, no `data_gaps`, no `label` (labels now come from `analytics.col.<key>` in i18n, else the key), type `integer` (not `number`), plus `array`.
2. Draft cells were scalars; real `evidence_refs` cells are arrays of objects (rendered as a count + list, never JSON).
3. Real envelope carries completeness fields; `complete` is null and `completeness` is `UNKNOWN`, so the UI says "Completeness not confirmed" and only shows a confirmed state if `complete === true`.
4. `after_local` is part of the request for doors.after_hours only (sample parameters echo it); the old code never sent it.
5. Real mode used to show raw JSON; it now normalizes. Unrecognized shapes (no `tool`/`columns`/`rows`/`parameters`) keep the raw fallback with export disabled.
Fixed in: `src/api/models/analytics.ts` (`RawAnalyticsResult`), `normalizeAnalyticsResult` in `normalize.ts` (`verified` flag gates export), `src/mocks/analytics.ts`.

## Update: `exclude_action` on GET /admin/audit
`contract/openapi.json` replaced again (`openapi.new.json` removed), `src/api/types.ts` regenerated. Only change: optional repeatable query `exclude_action` (array of 1-100 char strings, max 10; empty value 422). Answers open question 3 below. Verified by the owner: no filter total 380, `exclude_action=api.access_granted` total 41, `action` + the same `exclude_action` gives an empty page without error. Used by the Audit "Hide access events" toggle (see progress.md); `request()` now accepts array query values (repeated keys).

## Update: typed responses and `building_code` on /auth/me
`contract/openapi.new.json` replaced `contract/openapi.json` (then removed); `src/api/types.ts` regenerated with `npm run gen:api`. Paths unchanged (53); schemas 21 -> 58.
- Added 37 response schemas: `Admin*Response` (users, roles, permissions, scope options, access, invitation, account link, delete, audit), `Current*Response` and `CurrentUserScope` (adds `building_code`), `Dashboard*Response`, `DashboardLayoutDocument`, `DashboardLayoutWidgetPlacement`, `DashboardWidget*`. All generated objects carry an index signature (extra keys allowed).
- Still untyped (`200: {}`): `PUT /api/v1/dashboard/layout/default/{role_id}`.
- `AuthMeScope` gained `building_code: string | null` (display only); `building_id` kept. Mock scopes updated.
- New `src/api/contractChecks.ts` (types only, checked by `tsconfig.contract.json`, which is `strict`; the app config is not strict, so nullability would otherwise go unchecked). It is part of `npm run build`.

### Incompatibilities found
Fixed in our models (generated type clearly right, type-only change, app build unchanged; normalizers do not yet guard these nulls):
- `RawPerm.description`, `RawRole.created_at`, `RawUser.display_name`, `RawUser.created_at`, `RawScopeOptions.buildings[].building_code` and `.name`: now `string | null`.
- `RawAuditEntry.target_type`: now `string | null`; `target_id`: `string | number` -> `string | null` (schema has no number).

Listed, not changed (deliberate or risky):
- `AuthMeUser` is looser than `CurrentUserResponse`: `user`, `roles`, `effective` optional/nullable in ours (required in schema); schema `user_id`, `email`, `display_name` nullable (ours not); `enabledModules`, `auth_provider` are our drafts, not in the schema. Only the scope shape is checked both ways.
- `AuthMeAnonymous.auth_disabled` is `true` in ours (union discriminant), `boolean` in schema; `kind` is `string` in schema.
- `RawDeleteUserResult.status` is `'deleted'` in ours, `string` in schema.
- `RawInvitationResult.invite_url` optional in ours (dropped by the normalizer), required in schema; `AdminAccountLinkResponse` (resend, password-reset) has `url` (secret) and no Raw model (links are never read).
- `RawLayoutResponse.source` optional (correct for `layout/default`, which has its own schema without `source`) and widget `config` optional/nullable in ours; schema requires `source` and `config` (object) on the layout response.
- No Raw model, so not checked: `AdminRoleCreatedResponse` (no `created_at`), `AdminRoleDeletedResponse`, `AdminInvitationRevokedResponse`.
- Secrets: `invite_url` and `url` are returned in responses; unchanged handling (never read or logged).

## (a) Changelog

### Paths added (10)
`/admin/scope-options` (GET), `/admin/users/{user_id}/access` (GET, PUT), `/admin/users/{user_id}/disable` (POST), `/admin/users/{user_id}/enable` (POST),
`/api/v1/dashboard/layout` (GET, PUT), `/api/v1/dashboard/layout/default` (GET), `/api/v1/dashboard/layout/default/{role_id}` (PUT),
`/api/v1/dashboard/layout/restore-default` (POST), `/api/v1/dashboard/widgets` (GET), `/auth/forgot-password` (POST).

### Paths removed (1)
`/ask` (POST).

### Paths changed (5)
| Path | Change |
|------|--------|
| `DELETE /admin/users/{user_id}` | Now has an optional request body `DeleteUserConfirmation { confirm_email }` (`Body` is `DeleteUserConfirmation \| null`). |
| `POST /auth/session` | Description only: now exchanges an already-authenticated user session for its cookie; service tokens are not user logins. Not used by the frontend. |
| `GET /api/v1/data-gaps`, `GET /api/v1/freshness`, `GET /api/v1/sources/liveness` | Query parameters only reordered (`system_type` moved last). Set is unchanged except liveness, which **no longer lists `system_type`** (see drift). |

### Schemas
- Added: `DashboardLayout`, `WidgetSpec`, `UserAccessUpdate`, `PersonalAccessInput`, `DeleteUserConfirmation`.
- Removed: `AskRequest`.
- Changed: `ChatIn` (a `description` was added; the properties are identical).

### Not exposed
`/api/v1/connectors/*` management routes: only `POST /api/v1/connectors/test-connection` exists (no request or response schema).

## (b) Is `/ask` used in `src/`?
**No.** There are no call sites (searched `src/`, excluding the generated `src/api/types.ts`, which no longer contains it). Only the old `docs/frontend-contract.md` mentioned it; that entry is removed.

## (c) Drift report (mock-first routes)

**Key finding: no response is typed.** Every route below has `200: {}` (an untyped object) in the new OpenAPI, so our `Raw*` response models in `src/api/models/admin.ts` and `dashboardBuilder.ts` can be neither confirmed nor contradicted. They remain "code-derived, not sample-verified".

| Route | Request schema | Response schema |
|-------|----------------|-----------------|
| `GET /admin/users` | none (query params only) | none |
| `GET/PATCH /admin/users/{id}` | PATCH: `UserUpdate` | none |
| `DELETE /admin/users/{id}` | `DeleteUserConfirmation` (optional body) | none |
| `GET/PUT /admin/users/{id}/access` | PUT: `UserAccessUpdate` | none |
| `POST /admin/users/{id}/disable`, `/enable` | no body | none |
| `POST /admin/users/invitations` | `InviteRequest` | none |
| `POST .../invitation/resend`, `DELETE .../invitation`, `POST .../password-reset` | no body | none |
| `GET /admin/roles`, `GET /admin/permissions` | none | none |
| `POST /admin/roles` | `RoleCreate` | none |
| `PATCH /admin/roles/{id}` | `RoleUpdate` | none |
| `GET /admin/scope-options` | none | none |
| `GET /admin/audit` | none (query params only) | none |
| `GET /dashboard/widgets`, `GET/PUT /layout`, `POST /layout/restore-default`, `GET /layout/default`, `PUT /layout/default/{role_id}` | PUT: `DashboardLayout` | none |
| `POST /api/v1/connectors/test-connection` | none (no body schema) | none |
| `POST /auth/forgot-password`, `/auth/reset-password`, `/auth/accept-invite` | none (no body schema) | none |

### Request body comparison (what our code sends vs OpenAPI)

| Body | Our code | OpenAPI | Verdict |
|------|----------|---------|---------|
| DELETE user | `{ confirm_email: string }` | `DeleteUserConfirmation.confirm_email` has **no type** (any); the body itself is optional | Match. The body is optional in OpenAPI but we always send it (fine, and safer). |
| PUT access | `RawAccessBody { role_ids: number[], personal: { permission_codes: string[], scopes: RawScope[] } }` | `UserAccessUpdate { role_ids: int[], personal: PersonalAccessInput{ permission_codes: string[], scopes: RoleScopeInput[] } }`, all required | Match. `RoleScopeInput` fields are optional-nullable (`building_code?: string \| null`); ours are required-nullable, which is stricter and compatible. |
| Role create | `{ name, description? }` | `RoleCreate`: `name` 1..100 (required), `description` <=500 or null | Match. Length limits are not enforced client-side in the type; the dialogs validate separately. |
| Role patch | `{ name?, description?: string\|null, permission_codes?, scopes? }` | `RoleUpdate`: same four, all nullable/optional, `name` <=100 | Match. |
| User patch | `RawUserPatch { email?, display_name?, status?, expires_at?: string\|null, role_ids? }` | `UserUpdate`: `email` <=254, `display_name` <=200, `status` (free string), `expires_at` date-time or null, `role_ids` int[] | Match. We only send `email`, `display_name`, `expires_at` from the profile form. |
| Invitation | `{ email, display_name, roles: string[] (names), expires_at? }` | `InviteRequest`: `email`, `display_name`, `roles: string[]` required; `expires_at` date-time or null | Match (role **names**, as assumed). |
| Layout PUT | `RawLayout { version: number, theme: string, widgets[] }`, widget `{ widget_id, x, y, w, h, config }` | `DashboardLayout { version: const 1, theme: "system"\|"light"\|"dark", widgets: WidgetSpec[] (max 50) }`, `additionalProperties: false`; `WidgetSpec`: `widget_id` 1..64, `x` 0..11, `y` 0..1000, `w` 1..12, `h` 1..20, `config` free object | Names and required fields match. **Type looseness**: `version` is the literal `1` and `theme` is an enum; we type `number` and `string`. Not changed: the values come from the server and are passed through, and narrowing would ripple into the theme code. **Constraints not enforced client-side**: max 50 widgets, grid bounds (x <= 11, w <= 12 with x + w <= 12 presumably), `h` <= 20. Check the builder clamps these. |
| Widget `config` | `{ building_code?, system_type?, hours? }` | `config` is `object` with any keys | OpenAPI cannot confirm the keys. The server may reject unknown keys at runtime (see `fromLayout` comment). |
| Login | `{ email, password }` | `LoginRequest { email, password }` (both untyped, default `""`) | Match. |
| forgot/reset/accept-invite, test-connection | `{ email }` / `{ token, password }` | no body schema | Cannot verify; code-derived. |

### Response comparison
Nothing to compare (all untyped). Items we model without OpenAPI support, so they are the main risk once these routes go real:
- `RawLayoutResponse { layout, source: 'user' | 'role_default' }` (the `source` enum values are a guess).
- `RawWidgetCatalog { widgets: [{ widget_id, title, required_permission, scopes[] }] }`.
- `RawUser` flags `can_disable` / `can_delete`, `RawDeleteUserResult.removed`, `RawInvitationResult.invite_url`.
- `RawUserAccess.effective`, `RawScopeOptions` (`buildings[].building_id`, `system_types[].code`).

### Other drift found
1. `GET /api/v1/sources/liveness` lost the `system_type` query parameter, but `livenessFiltersToQuery` (`src/api/normalize.ts`) still sends it, so the system filter on the Liveness tab is now probably ignored by the server. Not changed here (behaviour, not a type error); decide with the backend whether to drop the filter from that tab.
2. `/auth/me` is untyped in OpenAPI too: its model is sample-verified only.
3. `PATCH /admin/users/{id}` still accepts `status` and `role_ids`; we do not send them (status goes through disable/enable, roles through PUT access). No drift.

### Model changes made
None in `admin.ts` / `dashboardBuilder.ts`: no mismatch was clearly wrong, and every response is untyped.
`src/api/models/auth_me.ts` was updated for the real `/auth/me` sample (see `docs/frontend-contract.md`).

## Open questions for the backend
1. Please add response schemas (`response_model`) to the admin, dashboard builder and `/auth/me` routes. Today every response is `{}`.
2. Is `DELETE /admin/users/{id}` without a body allowed, and what does it return when `confirm_email` is missing or wrong (status and code)?
3. Is `PATCH /admin/users/{id}` with `expires_at: null` meant to clear the expiry? (The profile form never sends an empty value for this reason.)
4. `DashboardLayout.theme` is an enum and `version` is `1`: is the server the only writer of those, or should the client send its own theme?
5. When is `GET/PUT /layout/default[/{role_id}]` meant to be used (a role-default editor)? We have no screen for it.
6. Why was `system_type` dropped from `/sources/liveness`?
7. When will `/api/v1/connectors/*` management routes be exposed (and which permission do they need besides `connectors.test`)?
8. Is `effective.permissions` ever `["*"]` for administrators, or always the explicit list? (We support both.)


## Sample-verified drift (Stage 2)

Compared `contract/samples/real/*.json` (redacted) with `src/api/models`, `src/api/normalize.ts`, hooks and `src/mocks`. Envelope key `_meta` is added by the capture script and ignored. Result: the models were already close; most drift was in mocks and a few nullable/optional fields.

| Sample | Verdict | Drift found and fix |
|--------|---------|---------------------|
| auth_me | match | Mock `user` had an extra `status` key: removed. `user` has only `user_id, email, display_name`. |
| admin_users / admin_user | match | Pagination `{ total, limit, offset, next_offset }` as modelled; `next_offset` is null on the last page. Mock keys already identical. Only `active` seen. |
| admin_user_access | match | `effective.scopes` here use `building_code` (not `building_id` as in /auth/me): types already correct (`RawScope`). |
| admin_scope_options | match | Buildings carry both `building_id` and `building_code`; we use the code only (role scopes are codes). Order is by code, not id. |
| admin_roles | match, extra: none | Mock catalogue descriptions and `alerts.run_detection.is_sensitive` (real: false) corrected. Real permission_codes arrive sorted by code. Real seed roles: Administrator, Operation, Security, Maintenance, Executive (+1 not in sample). |
| admin_permissions | extra fields | `count` and `groups: { category, items[] }` are not modelled: added `RawPermissionsList`. No hook uses it (roles has the catalogue). |
| admin_audit | partial | `target_id` is a string path (mock sent numbers): mock now stringifies. `detail` is an open object with `reason: null`: type is now `Record<string, unknown> \| null`. Real action `api.access_granted` and target type `api_endpoint` were unknown to the UI: added labels and mock rows. |
| dashboard_widgets | match | Scopes `{ building_id, building_code, system_type }` (all null) as modelled. |
| dashboard_layout | match | `source: "role_default"`. |
| dashboard_layout_default | drift | No `source` key: `RawLayoutResponse.source` is now optional (absent = default). |
| freshness | match | `state_counts` UPPERCASE keys, `open_gap` object, `last_received_at` null. Mock JSON has exactly the real keys and types (checked by script). |
| data_gaps | match | `cause_history` always `[]`, `closed_by`/`closed_at`/`gap_end` null. Mock JSON key-identical. |
| sources_liveness | envelope only | `items: []`; item shape NOT verified. |

Never thrown on: unknown extra keys (normalizers pick named fields only).
Null handling: audit `detail`, `actor_user_id`, `actor_email`, `source_ip`, `source_code`, `metric_code`, `event_type`, `last_received_at`, `open_gap`, `gap_end` are nullable in types and the UI. `last_observed_at` is non-null in the sample and stays `string`.

### Query parameters vs openapi.json
- `/sources/liveness`: accepts `building, building_code, source_code, state, limit, offset`. **No `system_type`**: no longer sent (`livenessFiltersToQuery`); the System filter is disabled on the Liveness tab with a tooltip. `LivenessFilters` no longer has `systemType`.
- `/freshness`: `system_type, building, state (UPPERCASE), asset_code, limit, offset` all exist. OK. (`building_code`, `source_code`, `metric_code` unused.)
- `/data-gaps`: `status, system_type, building, asset_code, limit, offset` all exist. OK. (`cause`, `since`, `source_code`, `building_code` unused.)
- `/admin/audit`, `/admin/users`: all sent parameters exist.

### Scope identifiers
- `/auth/me` `effective.scopes`: `{ building_id, system_type_code }` (ids). Type `AuthMeScope`; normalized into `useMe().scopes` and not shown in any editor.
- `/admin/roles`, `/admin/users/{id}/access`: `{ building_code, system_type_code }` (codes). Type `RawScope`; Scope editor uses `Scope { building: code, system: code }` and `fromScope` sends codes. Scope options use `building_code`.
- Dashboard catalogue: `{ building_id, building_code, system_type }` (both, separate type `RawCatalogScope`).
- Mixing found: none in code. Risk: comparing `useMe().scopes` (ids) with admin scopes (codes) would silently never match; documented on both types.

### Audit vocabulary
Sample has one `action` (`api.access_granted`) and one `target_type` (`api_endpoint`, target_id = request path); `detail` keys `method, reason, permission`. Our known actions (role.*, user.*, auth.*) are code-derived and kept; `api.access_granted` added. Both lists are open: unknown values render as plain text. `TARGET_TYPES` filter list gained `api_endpoint`. Note: the sample suggests every permitted API call is audited (265 entries from a few page loads): the log is noisy; ask the backend whether `action` filtering is expected.

### Roles / users
- Roles: `is_system: true` for all 6; `permission_codes` are strings from the 17-code catalogue; `scopes` use null for "all"; `description` non-null in the sample (type keeps nullable). Mock keeps invented custom roles (is_system false, empty scopes).
- Users: `status` only `active`; `can_disable`/`can_delete` both false for the sole administrator (so the real backend blocks disabling/deleting the last admin or self). Mock already covers pending and disabled with the same keys.

### Surprises / open questions for the backend
1. `/sources/liveness` returned `total: 0` and `snapshot_stale: true` (evaluated 2026-11-20): is liveness populated at all? Please send a sample with items.
2. `/api/v1/dashboard/layout/default` has no `source`; is that intended?
3. `/admin/audit` logs every successful API call (`api.access_granted`); is there an action filter value to hide it, and what are the denial actions (`api.access_denied`?)
4. `/auth/me` scopes use ids but admin endpoints use codes: could `/auth/me` also return `building_code`?
5. `last_observed_at` in freshness: can it be null for sources that never reported?
6. Pending/disabled user and `expires_at` samples; `cause` and gap `status` enums; `cause_history` item shape.

## Contract refresh 2

Source: fresh export (backend response-model batches 1 and 2), now `contract/openapi.json`; `src/api/types.ts` regenerated with `npm run gen:api`.

### Paths and schemas
- Paths: **added 0, removed 0, changed 0** versus the previous export (53 paths). What changed is typing of responses.
- Schemas: **added 63** (`Incident*`, `Alert*`, `DashboardView*`, `Freshness*`, `Liveness*`, `DataGap*`, `Chat*`, `Analytics*Response`, `Auth*Response`, `HealthResponse`, `ReadyResponse`), **removed 0, changed 0**.
- `building_code` on the AuthMe scope type was already present (nullable, next to `building_id`).

### Still untyped 2xx (no JSON response schema)
`POST /auth/forgot-password` (202, no body), `POST /alerts`, `POST /events`, `POST /api/v1/connectors/test-connection`, `PUT /api/v1/dashboard/layout/default/{role_id}`, `GET /api/v1/alerts/stream`, `GET /api/v1/alerts/stream/latest`, `POST /api/v1/ingest/batches`, `GET /api/v1/ingest/batches/{batch_id}`.

### Compile-time checks
`src/api/contractChecks.ts` (project `tsconfig.contract.json`, types only, emits nothing). `Resp<P, M>` / `Body<P, M>` read paths[P][M]; every pair is compared both ways: ours assignable to generated (we promise nothing the server does not declare) and generated assignable to ours (we require nothing the server marks optional or nullable). Not strict equality; index signatures are stripped before comparing. Covered: `/auth/me`, `/auth/login` body, all admin routes (and the 3 request bodies we send), dashboard builder, incidents (4 routes + status body), alerts (list, detail), dashboard legacy (filters, overview, trends, equipment-health), freshness, liveness (envelope only), data-gaps, chat (questions, reply, request), analytics (result, request).

### Known incompatibilities
`@ts-expect-error` lines in contractChecks.ts. "Fixed" = model changed in this refresh; "listed" = left as is because the fix ripples into UI/normalizers (the quicktype models type timestamps as `Date` and use string-literal enums; the wire is plain strings and `normalize.ts` converts).

| Route | Field | Kind | Status |
|---|---|---|---|
| GET /incidents, /incidents/{id} | first_ts, last_ts | type (Date vs string) | listed |
| same | severity, status, building, grouping_rule | enum narrowing | listed |
| POST /incidents/{id}/status | whole response | missing field (`recommended_actions`; ours is the list item) + Date/enums | listed |
| GET /incidents/{id}/evidence | events[] | missing field (schema events are an open object; ours require AlertEvent keys) | listed |
| GET /alerts, /alerts/{id} | first_ts, last_ts, detected_ts | type (Date) | listed |
| same | severity, status, detection_method, zone, system_type | enum narrowing | listed |
| GET /alerts/{id} | evidence.events/thresholds/facts/event_count | missing field (evidence is an open object) | listed |
| GET /dashboard/filters | systems[].assets | nullability (schema nullable) | fixed (Stage 2 Phase 2: `number \| null`; check `_DF2` now passes) |
| GET /dashboard/overview | window.from/to/as_of | type (Date) | listed |
| GET /dashboard/trends | window, buckets | type (Date) | listed |
| same | events_by_system | missing field (open object, ours fixed system keys) | listed (normalizer already defaults a missing system to `[]`) |
| same | access_granted, access_denied, hvac_avg_temp, bandwidth_* | nullability (schema: nullable arrays and nullable values) | fixed (Stage 2 Phase 2; `access_denied` null becomes `[]` in the normalizer) |
| GET /dashboard/equipment-health | window | type (Date) | listed |
| same | last_seen, reason | nullability (schema nullable) | fixed (Stage 2 Phase 2; null `last_seen` shows "Never", null `reason` becomes `''`) |
| same | building, status | enum narrowing | listed |
| GET /api/v1/freshness | building_code, last_observed_at, age_seconds, expected_interval_seconds, evaluated_at, evaluation_age_seconds, open_gap.* | nullability | listed (ripples into normalize.ts) |
| same | freshness, record_kind | enum narrowing | listed |
| GET /api/v1/sources/liveness | envelope + items[] | nullability, untyped items | fixed (Stage 2 Phase 2; `RawLivenessItem` from the schema; `_Lv1`/`_Lv2` now check the whole response both ways) |
| GET /api/v1/data-gaps | expected_interval_seconds, opened_in_work_hours, cause_updated_at, last_evaluated_at | nullability | listed |
| same | record_kind | enum narrowing | listed |
| same | cause_history[] | type (unknown[] vs typed) | fixed (`RawCauseChange`) |
| GET /chat/questions | extra | type (schema `any[]`, ours `string[]`) | listed |
| POST /chat (response) | window | type (ours unknown) | fixed (`{ hours } \| null`) |
| same | count, session_state | optionality (absent from the real reply) | fixed (optional in the model; normalizer folds to `null` / `undefined`). `_Cr2` now passes; `_Cr1` still fails only because ours allows `count: null` |
| POST /chat (request) | session_state | type (unknown vs object or null) | fixed |
| POST /api/v1/analytics/execute (response) | rows[] | type (ours `Record<string, unknown>[]`, schema typed rows) | listed (`_An1`) |
| same | quality | nullability (schema `string \| null`) | fixed (`_An2` now passes: unmodelled schema keys are tolerated by the index signature) |
| POST /api/v1/analytics/execute (request) | after_local | optionality (generator marks defaulted field required; server default 20:00:00) | listed (ours is right) |
| /auth/me, POST /admin/users/invitations (response), DELETE user | see earlier section | one-direction exceptions | listed earlier |

### Unverifiable (generated type is open)
- Liveness `items[].connector_status` (any JSON). Items are now typed from the schema, but no real item has ever been captured.
- Analytics `rows[].canonical_values`, `limitation_details[].details`.
- Chat `session_state`, `result`; `window` of alert explain.
- Alert `evidence`, `explanation`; incident evidence `events[]` and `facts`.
- `AlertCreate.facts`, `ChatIn.history` items and dashboard `WidgetSpec.config`.
- Routes without any response schema: see "Still untyped".

### Not checked (no frontend model yet)
`GET /dashboard/summary`, `POST /alerts/run`, `POST /alerts/{id}/explain`, `/auth/{session,logout,accept-invite,reset-password}`, `/auth/login` response, `/health`, `/ready`.

## Stage 2: Phase 2 sample drift review
Inputs: `contract/openapi.json`, `contract/samples/real/p2_*.json` (redacted, arrays cut to 5 items, strings to 200 chars), plus `analytics_doors.json`, `analytics_offline.json`, `analytics_empty.json` and `sources_liveness.json`. No backend call, no dev server. Shapes only are recorded here.

Classes: **Drift** = confirmed frontend drift, **OpenAPI** = OpenAPI/backend contract issue, **Unverified** = the sample lacks the data, **OK** = no issue.

### Sample to route to code
| Sample | Route | OpenAPI response | Frontend |
|---|---|---|---|
| p2_incidents | GET /incidents | IncidentListResponse | `models/incidents.ts`, `normalizeIncident`, `useIncidents` |
| p2_incident | GET /incidents/{id} | IncidentDetailResponse | `models/incident_draft.ts`, `normalizeIncidentDetail` |
| p2_incident_evidence | GET /incidents/{id}/evidence | IncidentEvidenceResponse | `RawIncidentEvidence` |
| p2_alerts, p2_alert | GET /alerts, /alerts/{id} | AlertListResponse, AlertDetailResponse | `models/alerts.ts`, `alert_detail.ts`, `normalizeAlert*` |
| p2_dashboard_filters / overview / trends / equipment_health | GET /dashboard/* | DashboardView*Response | `models/dashboard_*.ts`, `normalizeDashboardFilters/Overview/Trends/EquipmentHealth` |
| (none) | GET /dashboard/summary | DashboardViewSummaryResponse | no model, hook or screen uses it |
| p2_chat_questions, p2_chat | GET /chat/questions, POST /chat | ChatQuestionsResponse, ChatAnswerResponse | `models/chat.ts`, `normalizeChat*`, `ChatMessage` |
| p2_analytics_execute, analytics_empty, analytics_offline, analytics_doors | POST /api/v1/analytics/execute | AnalyticsExecuteResponse | `models/analytics.ts`, `normalizeAnalyticsResult` |
| sources_liveness | GET /api/v1/sources/liveness | LivenessResponse | `models/liveness.ts`, `normalizeLiveness`, `LivenessTab` |

### Findings
| # | Finding | Class | Action |
|---|---|---|---|
| 1 | POST /chat: the real reply has **no `count` and no `session_state`** (both optional in OpenAPI). Our model required them; `ChatMessage` tested `count !== null`, so `undefined` passed and rendered "Count: NaN". | Drift (user-visible bug) | Fixed: optional in `RawChatReply`, normalizer returns `count: null` and `sessionState: undefined`, `window: ?? null` |
| 2 | Chat `window` is `null` in the sample, `{hours}` or null in the schema; ours was `unknown`. | Drift (type only) | Fixed |
| 3 | Chat reply also carries `result` (a full analytics envelope), `limitations`, `data_as_of`, `tool_routing`, `source: DETERMINISTIC_ANALYTICS`. | OK (ignored, tolerated). Not shown in the UI. | none |
| 4 | Equipment health: `last_seen` and `reason` are nullable in the schema; `iso(null)` would show 1970 ("56 years ago"). Samples have strings. | Drift (latent) | Fixed: `lastSeen: string \| null` ("Never"), `reason ''`, null-safe sort |
| 5 | Trends: `access_denied`, `access_granted` are nullable arrays, series values nullable (sample: `access_granted` all null, `events_by_system` holds only the filtered system). | Drift (latent) | Fixed: model types, `access_denied ?? []`; missing systems already default to `[]` |
| 6 | Dashboard filters `systems[].assets` and overview `kpis[].unit` are nullable in the schema. | Drift (type) | Fixed (`unit ?? ''`) |
| 7 | Alerts: `title` is `string \| null` in the schema. The sample has strings. Alert detail `evidence` has a `source` key ("manual") we did not model. | Drift (latent / missing field) | Fixed: title falls back to `rule_id`; `AlertEvidence.source?` added |
| 8 | Incidents list: schema types `alert_ids` items as `integer \| null`; the detail route says `integer`. Samples hold integers only. | OpenAPI (looser than the data) | Normalizer drops nulls defensively; model type unchanged |
| 9 | Liveness: sample is `items: []`, so per the task the item shape comes from the schema (17 fields + `connector_status`, `connector_status_omitted`). `evaluated_at` and `evaluation_age_seconds` are nullable: `iso(null)` produced 1970. | Drift (model had `items: unknown[]` and non-null envelope) | Fixed: `RawLivenessItem`, `LivenessItem`, nullable envelope, `_Lv1`/`_Lv2` full both-way checks |
| 10 | Liveness tab still draws no rows and shows "not available yet" even when `total > 0`. The data is now typed and normalized, only the table is missing. | Frontend gap (feature, not drift) | Not changed: needs a table design and copy |
| 11 | Analytics `quality` is `string \| null` in the schema. | Drift (type) | Fixed (`_An2` now passes) |
| 12 | `p2_analytics_execute` / `p2_chat` doors `columns` lack `evidence_refs`: the capture script cut `columns` to 5 of 6 (`truncated_arrays`). `analytics_doors.json` has all 6. | OK (capture artifact). A p2 doors result would show `verified: false` only if the real API omitted the column. | none |
| 13 | Analytics `parameters.after_local` is echoed as `"20:00"` (HH:MM), not HH:MM:SS as our comment said. The normalizer does not read it. | Drift (comment only) | Fixed |
| 14 | Empty analytics results (`rows: []`, `total_rows: 0`, `status PARTIAL`, `complete null`, limitations present, `data_as_of null`) parse and render through the existing path. | OK | none |
| 15 | Incidents: sample timestamps use `+00:00`, alerts use `Z`, `detected_ts` has microseconds. `normalizeIncident` converts with `iso()`; alerts keep the string. Both parse in `Date`. | OK | none |
| 16 | Alerts `count` (29) with `limit` 5 is the total, not the page size; `AlertsPage` uses it as `total`. Incidents has no paging fields. | OK | none |
| 17 | Overview: sample `systems` lists all five systems even though the request filtered `system_type=HVAC`, while KPIs are filtered (`monitored_assets` 2). `asOf` uses `window.to`; `window.as_of` equals it in the sample. | Unverified (backend may intentionally show all tiles; which of `to` / `as_of` is "as of" is not documented) | none |
| 18 | Raw models still type timestamps as `Date` and several fields as string-literal unions (incidents, alerts, equipment `building`/`status`, alerts `zone`/`system_type`). The wire is strings; code only calls `iso()` / `new Date()` and the checks are listed above. | Drift (type only, no runtime effect) | Listed, not changed (would ripple into mocks and UI) |
| 19 | Equipment `floor` is a required integer in the schema; a backend characterisation test once hit a null floor. Samples have integers. | Unverified | none |
| 20 | Incident evidence: `events: []`, `evidence_count: 0`, `total: 0`, `unverified: []`. Event item shape (`verified`, `problem`) and the `facts` keys are not in any sample (schema: open objects). Same for alert `evidence.events`, `thresholds` and `explanation` (null). | Unverified | none |
| 21 | Incident detail: `recommended_actions: []` only; item shape comes from the schema (`id`, `priority`, `text`, `alert_ids`). | Unverified (item), OK (envelope) | none |
| 22 | `GET /dashboard/summary` sample is missing from `p2_*` and no frontend code uses the route. | Unverified | none |
| 23 | Liveness item semantics (`state` values, `reason_code` set, what `mass_stale` means) are free strings in the schema. | Unverified | none: `state` kept as sent |

Files changed: `src/api/models/{chat,alert_detail,liveness,analytics,dashboard_filters,dashboard_overview,dashboard_trends,dashboard_equipment-health}.ts`, `src/api/normalize.ts`, `src/api/contractChecks.ts`, `src/features/equipment/equipmentView.ts`, `src/components/equipment/{EquipmentDrawer,equipmentColumns}.tsx`, `src/features/freshness/LivenessTab.tsx`, `src/lib/i18n.ts` (`equipment.lastSeen.never`).
