# Permission and Operation Coverage (Package A)

This inventory reflects the current FastAPI route table, `app/boxes/identity/impl/rbac.py` route policy,
and the Socket.IO handlers in `app/main.py`. An HTTP permission is checked by the centralized
RBAC middleware before the handler runs; scoped data reads also need the caller's building and
system scope. A role with no `role_scopes` rows has no data scope. Ingestion uses source API-key
authentication and is separate from operator RBAC.

## REST operations and permissions

| Method and path | Guard | Catalog category | Notes |
|---|---|---|---|
| `GET /` | No specific permission | — | Public static dashboard shell; operational APIs still require their own authentication/permissions. |
| `GET /dashboard` | No specific permission | — | Public static dashboard shell; operational APIs still require their own authentication/permissions. |
| `GET /static/{path}` | No specific permission | — | Public static assets mounted from the dashboard bundle. |
| `GET /health`, `GET /ready` | No specific permission | — | Operational probes; health/readiness only. |
| `GET /setup` | `sources.manage` | sources | Connector/source setup page. |
| `GET /dashboard/filters` | `dashboard.view` | dashboard | Filter options are restricted to authorized building/system pairs. |
| `GET /dashboard/summary` | `dashboard.view` | dashboard | Summary query also enforces scope. |
| `GET /dashboard/overview` | `dashboard.view` | dashboard | Building/system filtered. |
| `GET /dashboard/trends` | `dashboard.view` | dashboard | Building/system filtered. |
| `GET /dashboard/equipment-health` | `equipment.view` | equipment | Building/system filtered. |
| `GET /alerts`, `GET /alerts/{alert_id}` | `alerts.view` | alerts | Collection and resource scope are checked. |
| `POST /alerts` | `alerts.run_detection` | alerts | Creates a manual alert as well as requiring this permission. |
| `POST /alerts/run` | `alerts.run_detection` | alerts | Runs detection. |
| `POST /alerts/{alert_id}/explain` | `alerts.explain` | alerts | Resource scope is checked. |
| `GET /incidents`, `GET /incidents/{incident_id}`, `GET /incidents/{incident_id}/evidence` | `incidents.view` | incidents | Incident building and linked evidence scopes are checked. |
| `POST /incidents/{incident_id}/status` | `incidents.ack` or `incidents.resolve` | incidents | Required permission depends on requested status. |
| `GET /chat/questions`, `POST /chat` | `chat.use` | chat | Chat/analytics inputs are restricted to authorized scope. |
| `POST /api/v1/analytics/execute` | `analytics.run` | analytics | Trusted building/system scope is enforced. |
| `GET /api/v1/alerts/stream`, `GET /api/v1/alerts/stream/latest` | `alerts.view` | alerts | Stream results are scoped to the user's current authorization. |
| `GET /api/v1/freshness`, `GET /api/v1/sources/liveness`, `GET /api/v1/data-gaps` | `sources.view` | sources | Freshness and data gaps are filtered by building and system in SQL. Liveness is source-level and denied to system-restricted users. |
| `POST /api/v1/connectors/test-connection` | `connectors.test` | sources | Connector connectivity check. |
| `GET /api/v1/discovery/{source}/tree`, `.../gaps`, `.../proposals` | `sources.view` | sources | Building-wide scope only (a system-restricted role is refused: one source feeds several systems). A source outside the caller's buildings is `404 SOURCE_NOT_FOUND`, the same as an unknown one. The policy row is in `rbac._POLICIES`. |
| `POST /api/v1/discovery/{source}/proposals/{proposal_id}/decision`, `POST /api/v1/discovery/{source}/discover-now` | `sources.manage` | sources | Same scope rule; the route checks the permission itself as well. A user id is required (refused with authentication off). The policy row is in `rbac._POLICIES`. Discover-now is paced (429 `DISCOVERY_TOO_SOON`, `Retry-After`) and refused with 409 `DISCOVERY_AUTH_FAILED` after a refused credential. |
| `GET /api/v1/estate`, `GET /api/v1/estate/{source}/nodes` | summary `dashboard.view`; nodes `equipment.view` (owner decision 2026-12-21; the seeded Executive role sees the summary only) | dashboard | Building-wide scope rows only (a system-restricted role gets `403 AUTH_FORBIDDEN`); out-of-scope or unknown source is `404 SOURCE_NOT_FOUND`, the same body. A caller who does not hold every building sees a source only when Discovery confirms one building (newest run fully labelled, at most one building node); the same applies to the discovery `tree`, `gaps`, `proposals`, `decision` routes and the chat discovery tool. Read-only; no Core row. Built in step 4.10 (two `rbac._POLICIES` rows; Ahmed's file: notice). Design: discovery design doc, section "Step A". |
| `GET /api/v1/estate/tree?building=<code>` | `equipment.view` | dashboard | Building-wide scope rows only. An unknown, out-of-scope or source-less building gives the same empty answer (`state: no_sources`). A caller who does not hold every building gets only sources whose newest run is fully labelled with at most one building node; nothing shows that another exists. |
| `POST /api/v1/discovery/{source}/placements`, `POST /api/v1/discovery/{source}/safety-confirmations` | `sources.manage` | sources | User id required. Same one-building rule, applied to the source and to the parent's source; a system name must already exist in the sources the caller sees. Audited in `discovery_audit`. The policy row is in `rbac._POLICIES`. |
| `POST /events` | `sources.manage` | sources | Legacy event write endpoint; service-token access is separately constrained. |
| `GET /api/v1/dashboard/widgets`, `GET /api/v1/dashboard/layout`, `GET /api/v1/dashboard/layout/default` | Authenticated identity; no specific permission | dashboard | Widget catalog is filtered by current permissions; saved layout reads are user-owned. |
| `PUT /api/v1/dashboard/layout`, `POST /api/v1/dashboard/layout/restore-default` | `dashboard.customize` | dashboard | Own layout only. |
| `PUT /api/v1/dashboard/layout/default/{role_id}` | `roles.manage` | administration | Role default layout. |
| `GET /admin/permissions`, `GET /admin/roles`, `POST /admin/roles`, `PATCH /admin/roles/{role_id}`, `DELETE /admin/roles/{role_id}` | `roles.manage` | administration | Permission catalogue and role administration. |
| `GET /admin/scope-options`, `GET /admin/users`, `GET /admin/users/{user_id}`, `PATCH /admin/users/{user_id}`, `DELETE /admin/users/{user_id}` | `users.manage` | administration | Scope picker and user administration. |
| `GET /admin/users/{user_id}/access`, `PUT /admin/users/{user_id}/access` | `users.manage` | administration | Shared roles plus that user's personal permission/scope role. |
| `POST /admin/users/invitations`, `POST /admin/users/{user_id}/invitation/resend`, `DELETE /admin/users/{user_id}/invitation`, `POST /admin/users/{user_id}/password-reset` | `users.manage` | administration | Invitation and administrator-issued reset links. |
| `GET /admin/audit` | `audit.view` | administration | Audit browsing. |
| `POST /auth/login`, `POST /auth/logout`, `POST /auth/session`, `GET /auth/me`, `POST /auth/change-password` | No specific permission | — | Authentication/session operations. Login is public; logout/session exchange use their existing credential checks; `/auth/me` and `/auth/change-password` require an authenticated user session (a service credential is refused) except auth-disabled mode, where change-password answers 403. |
| `GET /accept-invite`, `GET /accept-invitation`, `GET /reset-password`, `POST /auth/accept-invite`, `POST /auth/reset-password`, `POST /auth/forgot-password` | No specific permission | — | Public account-link pages/actions; one-time token checks and rate limits apply where implemented. |
| `POST /api/v1/ingest/batches`, `GET /api/v1/ingest/batches/{batch_id}` | No operator permission; source API key | sources | Ingestion authentication and source asset scope apply. |
| `POST /api/v1/ingest/inventory-snapshots`, `GET /api/v1/ingest/inventory-snapshots/state` | No operator permission; source API key with credential scope `ingest:inventory` | sources | Inventory snapshots (T2). The state view shows only the authenticated source's own snapshots. No operator read route exists yet. |
| `GET /docs`, `GET /redoc`, `GET /openapi.json`, `GET /docs/oauth2-redirect` | No specific permission | — | API documentation routes; availability depends on application configuration. |

## Socket.IO operations

| Event | Guard | Catalog category | Notes |
|---|---|---|---|
| `connect` | Authenticated user session and `alerts.view` (unless auth is explicitly disabled) | alerts | Service principals are rejected; user authorization is loaded from the database. |
| `disconnect` | No specific permission | — | Removes the socket's in-memory principal record. |
| Server emits `new_alert` | `alerts.view` and per-alert building/system scope | alerts | Current user/session/scope is rechecked for each alert batch; unresolved asset scopes are skipped. |

## Operations with no specific permission

The following do not have a named permission in the current catalog: health/readiness and static
dashboard entry routes; authentication/session/account-link flows; API docs; the read-only dashboard
builder catalog/layout reads (identity-authenticated); and ingestion routes (which use source API
keys instead). Some still require authentication or another credential. This section does not
mean those routes are anonymous by default.

## Catalog descriptions that do not fully describe enforcement

| Permission | Existing description | Observed guard/use | Suggested catalog wording |
|---|---|---|---|
| `alerts.run_detection` | “Trigger alert detection runs manually” | Also guards `POST /alerts`, which creates manual alerts. | “Run alert detection and create alerts manually.” |
| `users.manage` | “Create, activate and disable users and assign roles” | Also guards invitations, invitation cancellation/resend, password-reset links, scope options, and per-user permissions/scopes. | “Manage users, invitations, account links, role assignments, and per-user access scopes.” |
| `sources.manage` | “Create and change data sources, keys and asset mappings” | Also guards legacy `POST /events` and `/setup`. | “Manage sources, keys, mappings, source setup, and legacy event submission.” |
| `dashboard.view` | “View the dashboard overview, trends and equipment health” | Equipment health itself is guarded by `equipment.view`; `dashboard.view` guards filters and summary instead. | “View dashboard overview, trends, filters, and summary.” |

These are proposals only; the fixed permission catalog descriptions were not changed in Package A.
No permission was added or renamed. Any new catalog entry needs separate review and a migration.

## Package A per-user access additions

`GET /admin/permissions` retains the flat `items` and `count` response and now adds `groups`,
grouped by the catalog's `category`. `GET /admin/scope-options` returns current building IDs/codes/names
and system type codes. `GET` and `PUT /admin/users/{user_id}/access` expose shared role IDs,
personal permission codes/scopes, and effective permissions/scopes. The user's effective access is
made up of the assigned shared roles and one lazily created personal role. Each permission applies
only within the scopes of the role (shared or personal) that grants it. A personal role is hidden
from the shared role list and can be changed only through the per-user access route. Permission and
scope grants are checked against the acting administrator's own effective access. See migration
021 and `app/api/admin_api.py` for the storage and enforcement details.
