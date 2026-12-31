# Frontend API Contract

## 1. Conventions

| Item | Value |
|------|-------|
| Base URL | `/` (Vite dev proxy forwards to `http://localhost:8000`) |
| Auth | `POST /auth/login` sets HttpOnly cookie `anzma_session`. Use `credentials: "include"`. |
| Error shape | `{ detail: { code: string, message: string } }` |
| Pagination | `limit` + `offset` query params; response includes `count`, `limit`, `offset`. |
| Dates | ISO 8601 with `Z` suffix. Window `to` = latest stored record, **not** wall clock. |
| Hours param | 1–168 (default 24). Controls the look-back window. |
| System type (UI) | `HVAC \| NETWORK \| ACCESS \| CCTV \| FIRE_ALARM` |
| System type (DB) | `HVAC \| NETWORKING \| ACCESS_CONTROL \| CCTV \| FIRE_ALARM` |

Shape labels used below: **[sample-verified]** (a real sample exists: only `/auth/me`), **[from OpenAPI (typed)]** (a typed request/response schema exists in `contract/openapi.json`; for the admin, dashboard-builder and `/auth/me` groups our `Raw*` models are compile-checked against it in `src/api/contractChecks.ts`) and **[code-derived, not sample-verified]** (from the backend code or our own models; no schema, no sample). Unlabeled older sections predate this scheme and are sample- or code-derived as originally written. Drift details: `docs/contract-refresh.md`.

**Shape status after contract refresh 2** (response typed in OpenAPI; `src/api/contractChecks.ts` compares our model in both directions; a deviation is a `@ts-expect-error` listed in `docs/contract-refresh.md` "Known incompatibilities"):

| Routes | Status |
|---|---|
| `/auth/me`, all `/admin/*`, `/api/v1/dashboard/{widgets,layout,layout/default}` (GET), `POST /auth/login` body, `POST /chat` body | from OpenAPI (typed), passes both checks (admin responses also sample-verified where a sample exists) |
| `/incidents`, `/incidents/{id}`, `/incidents/{id}/evidence`, `POST /incidents/{id}/status`, `/alerts`, `/alerts/{id}`, `/dashboard/{filters,overview,trends,equipment-health}`, `/api/v1/freshness`, `/api/v1/sources/liveness` (envelope), `/api/v1/data-gaps`, `/chat/questions`, `POST /chat` response, `POST /api/v1/analytics/execute` | from OpenAPI (typed) for the response, but our model deviates (Date/enum/nullability, see known incompatibilities); trust the generated type over the model where they differ. Samples remain the evidence where they exist (freshness, data-gaps, alerts, dashboard, chat, analytics) |
| liveness `items[]` (`connector_status`), analytics `rows[].canonical_values` and `evidence_refs`, chat `session_state` / `result`, alert and incident `evidence` / `events` / `facts` payloads | unverifiable (open type) |
| `/dashboard/summary`, `/alerts/run`, `/alerts/{id}/explain`, `/incidents/{id}` actions, `/auth/{session,logout,accept-invite,reset-password,forgot-password}`, `/health`, `/ready` | from OpenAPI (typed), no frontend model yet, not checked |
| `GET /api/v1/alerts/stream`, `/alerts/stream/latest`, `PUT layout/default/{role_id}`, `POST /alerts`, `/events`, `/api/v1/ingest/*`, `/connectors/test-connection` | untyped (200 without JSON schema): code- or sample-derived |


## 2. Endpoints

### Auth

**POST /auth/login** — Body `{ email, password }` [from OpenAPI: `LoginRequest`]. Sets cookie. Response: _unknown_.
**GET /auth/me** [from OpenAPI (typed: `CurrentUserResponse`); sample-verified for the pre-`building_code` shape]
```ts
{ kind: "user", user_id: number, email: string, display_name: string,
  user: Record<string, unknown>,          // raw user record, keys not modelled
  roles: string[],                        // e.g. ["Administrator"]
  effective: {
    permissions: string[],                // 17 codes for an Administrator; "*" (if ever sent) means everything
    scopes: { building_id: number | null, building_code: string | null, system_type_code: string | null }[] } }  // null = all of it; building_code is display only
```
When auth is disabled the response is only `{ kind: "anonymous", auth_disabled: true }`: the frontend then treats every action as allowed (`usePermissions().can()` is true).
Permission codes (Administrator): `alerts.explain alerts.run_detection alerts.view analytics.run audit.view chat.use connectors.test dashboard.customize dashboard.view equipment.view incidents.ack incidents.resolve incidents.view roles.manage sources.manage sources.view users.manage`. The UI hides nav items and disables write actions from these; the server stays the authority (403 -> ForbiddenState).
**POST /auth/logout** — Clears session. No body.
**POST /auth/session** [from OpenAPI, no schema] — exchanges an already-authenticated user session for its cookie. Not used by the frontend.

### Public account endpoints
No session needed. Pages: `/forgot-password`, `/reset-password`, `/accept-invite` (outside the auth guard and the shell). Error shape as in section 1. Success bodies are _unknown_; the frontend does not read them and redirects to `/login` with a notice.

**POST /auth/forgot-password** [path from OpenAPI, no body schema; rest code-derived] — Body: `{ email: string }`. Always `202` with a generic message, also for unknown accounts (never reveals whether an account exists). Errors: `429 AUTH_RATE_LIMITED` (`Retry-After`), `503 ACCOUNT_EMAIL_NOT_CONFIGURED` or `ACCOUNT_EMAIL_DELIVERY_FAILED`.
**POST /auth/reset-password** and **POST /auth/accept-invite** — Body: `{ token: string, password: string }`. Errors: `ACCOUNT_TOKEN_INVALID` (invalid, expired or already used: one message for all three), `422 AUTH_PASSWORD_POLICY` (message from the server; min 12, max 256 characters), `429 AUTH_RATE_LIMITED`.
- The emailed link is `FRONTEND_URL + path + "#token=<raw>"`: the secret is in the URL fragment. The frontend reads it once into memory, removes it with `history.replaceState`, and never stores or logs it.
- No endpoint pre-validates a token: an invalid token is only discovered on submit.

### Dashboard

**GET /dashboard/filters**
```ts
{ systems: { code: string, assets: number }[],  // DB codes ("NETWORKING" etc.)
  buildings: { building_id: number, building_code: string, name: string }[],
  data_start: string, data_end_exclusive: string }
```
**GET /dashboard/summary** — Query: `system_type?`, `building_id?`, `start_time?`, `end_time?`
```ts
{ filters: { system_type: string | null, building_id: number | null,
    start_time: string, end_time_exclusive: string,
    data_start: string, data_end_exclusive: string },
  kpis: {
    monitored_assets: { value: number, unit: string },
    healthy_assets_pct: { value: number, unit: string,
      status_counts: { critical: number, no_data: number, warning: number, unknown: number, normal: number } },
    alerts_raised: { value: number, unit: string },
    critical_alerts: { value: number, unit: string },
    alert_rate_per_hour: { value: number, unit: string },
    avg_zone_temp: { value: number, unit: string },
    avg_packet_loss: { value: number, unit: string },
    heartbeat_compliance: { value: number, unit: string, received: number, expected: number } } }
```

**GET /dashboard/overview** — Query: `hours?`, `system_type?`, `building?`
```ts
{ window: { from: string, to: string, hours: number, as_of: string, reference: string },
  systems: { type: SystemTypeUI, status: HealthStatus,
    assets: number, ok: number, warning: number, critical: number,
    no_data: number, unknown: number }[],
  kpis: { key: string, label: string, value: number | null, unit: string,
    definition: string, sub: string | null }[],
  incident_bars: { asset_id: number, asset_name: string, system_type: SystemTypeUI,
    resolved: number, warning: number, critical: number, info: number }[] }
```
KPI cards worth knowing: `critical_alerts` is labelled **"Critical events"** (key unchanged): critical device events in `event_records` inside the window. `open_critical_alerts` is **"Open critical alerts"**: rows of the `alerts` table, severity critical, status open or acknowledged, for the selected building/system and the caller's scope, with no time window. The two are different numbers by design; the frontend only displays `label`, `value` and `definition` from the server. `/dashboard/summary` is unchanged and has no `open_critical_alerts`.
**GET /dashboard/trends** — Query: `hours?`, `system_type?`, `building?`
```ts
{ window: { from: string, to: string, hours: number },
  bucket_minutes: number, buckets: string[],  // ~24 ISO timestamps
  events_by_system: Record<SystemTypeUI, number[]>,
  hvac_avg_temp: (number | null)[],           // Celsius
  bandwidth_avg: (number | null)[], bandwidth_peak: (number | null)[],
  bandwidth_unit: string,                     // "%"
  access_granted: null[],                     // always null (never stored)
  access_denied: number[],
  top_assets: { labels: string[], values: number[] } }
```
**GET /dashboard/equipment-health** — Query: `hours?`, `system_type?`, `building?`
```ts
{ window: { from: string, to: string, hours: number },
  items: { asset_id: number, name: string, system_type: SystemTypeUI,
    building: string, floor: number, zone: string,
    status: HealthStatus, reason: string,
    events: number, faults: number, warnings: number, criticals: number,
    active_criticals: number, last_seen: string }[] }
```

### Alerts

**GET /alerts** — Query: `limit?` (1–500, default 50), `offset?`, `severity?`, `system_type?`, `status?`, `building?`
```ts
{ count: number, limit: number, offset: number, items: Alert[] }
```
**GET /alerts/{alert_id}** — Same as `Alert` plus:
```ts
{ evidence: {
    facts: Record<string, unknown>,        // e.g. { open: true, zone: string, reason: string, duration_min: number }
    events: { ts: string, ref: string, unit: string | null, value: unknown,
      source: string, details: Record<string, unknown>,
      event_id: number, record_id: number, event_type: string }[],
    thresholds: Record<string, number>,    // e.g. { limit_min: 15 }
    event_count: number } | null,
  explanation: { answer: string, window: unknown, evidence: unknown, language: string, ai_source: string,
    tool_used: string, model_used: string, references: unknown[], validation: unknown,
    limitations: unknown[], probable_causes: unknown[], recommendations: unknown[],
    data_sufficiency: unknown, evidence_verification: unknown } | null,
  explanation_source: string | null }
```
**POST /alerts/{alert_id}/explain** — Query: `use_llm?` (bool, default false). Response: _unknown_.

```ts
type Alert = {
  id: number, rule_id: string, detection_method: DetectionMethod,
  severity: Severity, status: AlertStatus, title: string, summary: string,
  first_ts: string, last_ts: string, detected_ts: string,
  incident_id: number | null, asset_id: number,
  asset_name: string, zone: string, system_type: SystemTypeUI }
```

### Incidents

**GET /incidents** — Query: `building?`, `system_type?` — `{ incidents: Incident[] }`
**GET /incidents/{incident_id}** — Response: list item + `recommended_actions` (no `alerts`) [from backend code, no success sample].
**GET /incidents/{incident_id}/evidence** — Response: `{ incident_id, alerts[{alert_id, rule_id, evidence_count, facts, events}], total, verified, unverified[] }` [from backend code, no success sample].
**POST /incidents/{incident_id}/status** — Body: `{ status: IncidentStatus }`. Transitions: open→acknowledged→resolved (final). Response: _unknown_.

```ts
type Incident = {
  id: number, title: string, severity: string,  // lowercase: "critical" | "warning" | ...
  status: IncidentStatus, first_ts: string, last_ts: string,
  grouping_rule: string, location_id: number, zone: string, building: string,
  alert_ids: number[], rank: number }
```

### Chat

**GET /chat/questions** — `{ questions: string[], extra: string[], intents: string[] }`
**POST /chat** — Body: `{ message: string, building_code?: string, hours?: number, use_llm?: boolean, history?: unknown[], session_state?: unknown }`
```ts
{ answer: string, language: string, source: string,  // e.g. "DATABASE"
  grounding: { passed: boolean },
  sources: { ref: string, text: string }[],
  data_sufficient: boolean, window: unknown | null,
  count: number | null, session_state: Record<string, unknown>,
  request_draft?: { title: string, building_id: number | null, system_type_code: string | null, equipment: string | null,
    priority: "urgent" | "normal" | "low", team_id: number | null, notes: string } }  // not in openapi.json yet, no sample
```
`request_draft` pre-fills the request form; nothing is saved until the user submits it through `POST /tickets`.
`/ask` was removed from the backend (contract refresh); the frontend never used it.

### Freshness / Source Liveness / Data Gaps

**GET /api/v1/freshness** [sample-verified] — Query: `building?`, `building_code?`, `system_type?`, `source_code?`, `asset_code?`, `metric_code?`, `state?`, `limit?` (100), `offset?`
```ts
{ evaluated_at: string, evaluation_age_seconds: number, snapshot_stale: boolean,
  state_counts: Record<FreshnessState, number>,
  limit: number, offset: number, total: number, next_offset: number,
  items: { building_code: string, source_code: string | null,
    asset_code: string, record_kind: "event" | "telemetry",
    metric_code: string | null, event_type: string | null,
    freshness: FreshnessState,
    last_observed_at: string, last_received_at: string | null,
    age_seconds: number, expected_interval_seconds: number, evaluated_at: string,
    open_gap: { gap_start: string, detected_at: string,
      expected_interval_seconds: number,
      opened_in_work_hours: boolean, cause: string } | null }[] }
```
**GET /api/v1/sources/liveness** [envelope sample-verified; items NOT verified] — Query: `building?`, `building_code?`, `source_code?` (`system_type` was removed from the backend), `state?`, `limit?` (100), `offset?`
```ts
{ evaluated_at: string, evaluation_age_seconds: number, snapshot_stale: boolean,
  limit: number, offset: number, total: number, next_offset: number | null,
  items: unknown[] }   // sample returned empty items; per-item shape unknown
```
**GET /api/v1/data-gaps** [sample-verified; `cause_history` inner shape unknown (always empty)] — Query: `status?` ("open"), `cause?`, `building?`, `building_code?`, `system_type?`, `source_code?`, `asset_code?`, `since?`, `limit?` (100), `offset?`
```ts
{ status: string, limit: number, offset: number, total: number, next_offset: number | null,
  items: { building_code: string, source_code: string | null,
    asset_code: string, record_kind: "event" | "telemetry",
    metric_code: string | null, event_type: string | null,
    gap_start: string, gap_end: string | null,
    detected_at: string, expected_interval_seconds: number,
    opened_in_work_hours: boolean, cause: string, cause_updated_at: string,
    closed_by: string | null, closed_at: string | null,
    last_evaluated_at: string, cause_history: unknown[] }[] }
```

### Admin

Permissions: `users.manage` (users, invitations, access), `roles.manage` (roles), `audit.view` (audit). **Responses are typed in OpenAPI** (`Admin*Response` schemas) **[from OpenAPI (typed)]**, except `PUT /api/v1/dashboard/layout/default/{role_id}` (still `200: {}`). GET responses are also **[sample-verified]** (Stage 2, redacted real samples; kept where a sample exists). Writes: request and response schemas from OpenAPI; no real response samples. Modelled in `src/api/models/admin.ts` (see also `docs/draft-shapes.md`). Request bodies are from OpenAPI where a schema is named.

| Method | Path | Request | Request source |
|--------|------|---------|----------------|
| GET | `/admin/users` | `q?`, `status?`, `limit?` (1–200), `offset?` | query only |
| GET | `/admin/users/{user_id}` | — | — |
| PATCH | `/admin/users/{user_id}` | `{ email?, display_name?, status?, expires_at?, role_ids?: number[] }` | from OpenAPI (`UserUpdate`) |
| DELETE | `/admin/users/{user_id}` | optional body `{ confirm_email }`; the frontend always sends it | from OpenAPI (`DeleteUserConfirmation`, field untyped) |
| POST | `/admin/users/{id}/disable` | no body, idempotent | path from OpenAPI |
| POST | `/admin/users/{id}/enable` | no body, idempotent | path from OpenAPI |
| GET | `/admin/users/{id}/access` | — | path from OpenAPI |
| PUT | `/admin/users/{id}/access` | `{ role_ids: number[], personal: { permission_codes: string[], scopes: { building_code?, system_type_code? }[] } }` (replaces the whole set) | from OpenAPI (`UserAccessUpdate`) |
| POST | `/admin/users/invitations` | `{ email, display_name, roles: string[] (role NAMES), expires_at? }` | from OpenAPI (`InviteRequest`) |
| POST | `/admin/users/{id}/invitation/resend` | — | path from OpenAPI |
| DELETE | `/admin/users/{id}/invitation` | — | path from OpenAPI |
| POST | `/admin/users/{id}/password-reset` | — | path from OpenAPI |
| GET | `/admin/permissions` | — | — |
| GET | `/admin/roles` | — | — |
| POST | `/admin/roles` | `{ name (1–100), description? (<=500) }` | from OpenAPI (`RoleCreate`) |
| PATCH | `/admin/roles/{role_id}` | `{ name?, description?, permission_codes?: string[], scopes?: { building_code?, system_type_code? }[] }` | from OpenAPI (`RoleUpdate`) |
| DELETE | `/admin/roles/{role_id}` | — | — |
| GET | `/admin/scope-options` | — (buildings and systems the actor may grant) | path from OpenAPI |
| GET | `/admin/audit` | `action?`, `actor_user_id?`, `target_type?`, `target_id?`, `occurred_after?`, `occurred_before?`, `limit?` (50), `offset?` | query only |

Response shapes: all [from OpenAPI (typed)]; GET also [sample-verified, one active user only: pending/disabled values unverified]; write responses have no real sample. Nullable per schema: `display_name`, `created_at` (users, roles), permission `description`, audit `target_type` / `target_id`, scope-option `building_code` / `name`. Users list `{ items, total, limit, offset, next_offset }` with `can_disable` / `can_delete` flags per user; roles list `{ items, count, permission_catalogue }`; access `{ role_ids, personal, effective }`; delete `{ status: "deleted", user_id, removed }`; invitation `{ user_id, status, invite_url?, expires_at, email_status }` (`invite_url` is a secret: never read or logged; `503` = user created but email failed); audit `{ items, total, limit, offset, next_offset }` (entries: `audit_id, occurred_at, actor_user_id, actor_email, action, target_type, target_id (string), detail (open object), source_ip`); `/admin/permissions` `{ items, count, groups: { category, items }[] }` (not called: roles carries the catalogue); `/admin/scope-options` `{ buildings: { building_id, building_code, name }[], system_types: { code }[] }`.
**Scope identifiers differ by endpoint**: `/auth/me` effective.scopes = `{ building_id (id), system_type_code }`; `/admin/roles` and `/admin/users/{id}/access` scopes = `{ building_code (code), system_type_code }`; dashboard widget scopes = `{ building_id, building_code, system_type }`.
A scope with `null` building or system means ALL of it; an empty scope list means NO data access. System codes are DB codes.

### Dashboard builder (`/api/v1/dashboard/*`, permission `dashboard.customize` to write)

Paths, the **PUT** body and all responses are [from OpenAPI (typed)] (`DashboardLayoutResponse`, `DashboardDefaultLayoutResponse`, `DashboardWidgetsResponse`; `PUT layout/default/{role_id}` response untyped); GET `widgets`, `layout` and `layout/default` are also [sample-verified] (`layout/default` has no `source` key) (`src/api/models/dashboardBuilder.ts`).

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/v1/dashboard/widgets` | catalogue of widgets this user may use: `{ widgets: { widget_id, title, required_permission, scopes[] }[] }` |
| GET | `/api/v1/dashboard/layout` | `{ layout, source }` (`source`: only `"role_default"` seen; the saved-layout value is expected `"user"`, unverified); may be shorter than saved (widgets the user lost access to are dropped) |
| PUT | `/api/v1/dashboard/layout` | body `DashboardLayout` [from OpenAPI]: `{ version: 1, theme: "system"\|"light"\|"dark", widgets: WidgetSpec[] (max 50) }`, no extra fields allowed |
| POST | `/api/v1/dashboard/layout/restore-default` | deletes the custom layout |
| GET | `/api/v1/dashboard/layout/default` | role default layout (no screen yet) |
| PUT | `/api/v1/dashboard/layout/default/{role_id}` | body `DashboardLayout` (no screen yet) |

`WidgetSpec` [from OpenAPI]: `{ widget_id: string (1–64), x: int 0–11, y: int 0–1000, w: int 1–12, h: int 1–20, config?: object }`. `config` keys (`building_code`, `system_type`, `hours`) are code-derived.

### Connectors

**POST /api/v1/connectors/test-connection** — permission `connectors.test`. [path from OpenAPI; no request or response schema.] The `/api/v1/connectors/*` management routes are not exposed by the backend yet.

### Analytics

**POST /api/v1/analytics/execute** — Body: `{ analysis: "doors.after_hours" | "devices.offline_frequency", start_date: string, end_date: string, building_code?: string, after_local?: string }`. Response: _unknown_.

### Device problems (`/devices/*`)
- `GET /devices/problems?view=problems|silent&building=CODE&system=CODE&days=N&limit=1-200&offset=N` (`equipment.view`) -> `{items, total, buildings, systems}`. Shapes: `src/api/models/devices.ts`. `days` never hides a device that is still disconnected.
- `GET /devices/{asset_id}/history` (`equipment.view`): every outage since monitoring started, reviews, visible tickets.
- `POST /devices/{asset_id}/review` `{action: solved|removed, reason}` (`tickets.manage`): 409 `DEVICE_STILL_DISCONNECTED` / `DEVICE_NOT_LISTED`, 422 `DEVICE_REASON_REQUIRED`.
- `POST /devices/{asset_id}/ticket` `{title, team_id, priority, notes}` (`tickets.create`) -> 201 `{id, number}`: 409 `DEVICE_HAS_TICKET`.

## 2b. Not covered by the samples

- Admin users: a single active user. No `pending` or `disabled` user, so `status`, `expires_at` and `disabled_at` non-null values, and `can_disable`/`can_delete` = true are unverified.
- `/sources/liveness`: `items` is empty, so the item shape is not verified.
- Enum values not present: audit `action` (only `api.access_granted`) and `target_type` (only `api_endpoint`); gap `cause` (only `UNKNOWN`); freshness states `FRESH`/`STALE`/`UNKNOWN` (all 27 rows `MISSING`); data-gaps `status` (only `open`); layout `source` (only `role_default`, never `user`); `theme` (only `system`).
- Empty lists: `cause_history` (always `[]`), personal permissions/scopes (empty), restricted roles with `scopes: []` (no data access).
- Scopes: only unrestricted `{ null, null }` for the administrator in `/auth/me` and the access endpoint; role scopes with a building code are not shown.
- Arrays are truncated to 5 items; totals are in `_meta`. Write endpoints were never called.

## 3. Enums & Status Values

```ts
type Severity        = "INFO" | "WARNING" | "CRITICAL"
type AlertStatus     = "OPEN" | "ACKNOWLEDGED" | "RESOLVED"
type IncidentStatus  = "open" | "acknowledged" | "resolved"   // lowercase
type SystemTypeUI    = "HVAC" | "NETWORK" | "ACCESS" | "CCTV" | "FIRE_ALARM"
type HealthStatus    = "CRITICAL" | "WARNING" | "UNKNOWN" | "OK"
type DetectionMethod = "THRESHOLD" | "ANOMALY"
type FreshnessState  = "FRESH" | "MISSING" | "STALE" | "UNKNOWN"
```

**Incident transitions:** open → acknowledged → resolved (final, `POST /incidents/{id}/status`).
**Equipment health:** CRITICAL = active critical conditions; WARNING = active warnings / missing telemetry; UNKNOWN = never sent data; OK = none of the above.

**Casing quirks:** Alerts use UPPERCASE for severity and status (`"WARNING"`, `"RESOLVED"`). Incidents use lowercase (`"critical"`, `"open"`). The frontend must normalize when comparing across entities.

## 4. Realtime: Socket.IO Alerts

| Item | Value |
|------|-------|
| Transport | Socket.IO (default path `/socket.io`) |
| Auth | `auth` payload on connect OR HttpOnly cookie (same-origin browser sends it automatically); user needs `alerts.view` permission; re-checked per delivery batch |
| Event | `new_alert` — payload is a single `Alert` object |
| Scope | Server filters per-socket by user RBAC; revokes unauthorized sockets |

**Backfill flow:**
1. `GET /api/v1/alerts/stream/latest` → `{ latest_event_id: number }`
2. `GET /api/v1/alerts/stream?after_id={last}&limit=200` → `{ items: Alert[], after_id: number, next_after_id: number, has_more: boolean }` — oldest-first; page until `has_more === false`.
3. Connect Socket.IO; merge incoming `new_alert` events by `id`.

## 5. Unknowns

No sample and no OpenAPI response schema for:
- `POST /auth/login` — response body after cookie is set
- `POST /alerts/{alert_id}/explain` — response shape
- `GET /incidents/{incident_id}` — detail response (sample was an error; success shape unknown)
- `GET /incidents/{incident_id}/evidence` — response shape (sample was an error; success shape unknown)
- `POST /incidents/{incident_id}/status` — response after transition
- `GET /api/v1/sources/liveness` — per-item shape (envelope documented; sample had empty items)
- `POST /api/v1/analytics/execute` — response shape
- `explanation` inner shapes need a sample; POST /alerts/{id}/explain probably returns the same object.
- `PUT /api/v1/dashboard/layout/default/{role_id}` response (untyped in OpenAPI). All other `/admin/*` and `/api/v1/dashboard/*` responses are now typed; real samples exist only for the GETs.
- `POST /api/v1/connectors/test-connection`, `POST /auth/forgot-password|reset-password|accept-invite` — no request or response schema
