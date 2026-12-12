# Contract refresh (OpenAPI 44 -> 53 paths)

Source: `contract/openapi.json` (was `openapi.new.json`), `src/api/types.ts` regenerated with `npm run gen:api`.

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
