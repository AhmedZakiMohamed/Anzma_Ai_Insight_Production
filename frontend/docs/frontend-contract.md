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

## 2. Endpoints

### Auth

**POST /auth/login** — Body: `{ email: string, password: string }`. Sets cookie. Response: _unknown_.
**GET /auth/me** — `{ kind: "user", user_id: number, email: string, display_name: string }`
**POST /auth/logout** — Clears session. No body.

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
**GET /incidents/{incident_id}** — Response: _unknown_.
**GET /incidents/{incident_id}/evidence** — Response: _unknown_.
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
  count: number | null, session_state: Record<string, unknown> }
```
**POST /ask** — Body: `{ question: string, use_llm: boolean }`. Response: _unknown_ (OpenAPI: generic object).

### Freshness / Source Liveness / Data Gaps

**GET /api/v1/freshness** — Query: `building?`, `building_code?`, `system_type?`, `source_code?`, `asset_code?`, `metric_code?`, `state?`, `limit?` (100), `offset?`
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
**GET /api/v1/sources/liveness** — Query: `building?`, `building_code?`, `system_type?`, `source_code?`, `state?`, `limit?` (100), `offset?`
```ts
{ evaluated_at: string, evaluation_age_seconds: number, snapshot_stale: boolean,
  limit: number, offset: number, total: number, next_offset: number | null,
  items: unknown[] }   // sample returned empty items; per-item shape unknown
```
**GET /api/v1/data-gaps** — Query: `status?` ("open"), `cause?`, `building?`, `building_code?`, `system_type?`, `source_code?`, `asset_code?`, `since?`, `limit?` (100), `offset?`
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

### Admin (brief)

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `/admin/users` | `q?`, `status?`, `limit?` (1–200), `offset?` |
| GET | `/admin/users/{user_id}` | — |
| PATCH | `/admin/users/{user_id}` | `{ email?, display_name?, status?, expires_at?, role_ids?: number[] }` |
| DELETE | `/admin/users/{user_id}` | — |
| POST | `/admin/users/invitations` | `{ email, display_name, roles: string[], expires_at? }` |
| POST | `/admin/users/{id}/invitation/resend` | — |
| DELETE | `/admin/users/{id}/invitation` | — |
| POST | `/admin/users/{id}/password-reset` | — |
| GET | `/admin/permissions` | — |
| GET | `/admin/roles` | — |
| POST | `/admin/roles` | `{ name, description? }` |
| PATCH | `/admin/roles/{role_id}` | `{ name?, description?, permission_codes?: string[], scopes?: object[] }` |
| DELETE | `/admin/roles/{role_id}` | — |
| GET | `/admin/audit` | `action?`, `actor_user_id?`, `target_type?`, `target_id?`, `occurred_after?`, `occurred_before?`, `limit?` (50), `offset?` |

All admin response shapes: _unknown_.

### Analytics

**POST /api/v1/analytics/execute** — Body: `{ analysis: "doors.after_hours" | "devices.offline_frequency", start_date: string, end_date: string, building_code?: string, after_local?: string }`. Response: _unknown_.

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
- `POST /ask` — response shape (OpenAPI: generic `object`)
- `GET /api/v1/sources/liveness` — per-item shape (envelope documented; sample had empty items)
- `POST /api/v1/analytics/execute` — response shape
- `explanation` inner shapes need a sample; POST /alerts/{id}/explain probably returns the same object.
- All `/admin/*` responses — users, roles, permissions, audit log
