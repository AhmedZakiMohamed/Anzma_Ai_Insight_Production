# API permissions and data scopes

## Enforcement

Authenticated local users are checked by the central HTTP middleware in `app/main.py`.
The route-policy table and `require(permission)` guard live in `app/boxes/identity/impl/rbac.py`;
an authenticated operational route without a policy fails closed. Effective permissions
and scopes come from the user's active roles, loaded from migration 017's
`user_roles`, `role_permissions`, and `role_scopes` tables. Each permission applies only
within the scopes of the roles that grant it: once a route's permission is known, the
middleware narrows the request's authorization to those scopes
(`Authorization.for_permissions`). Two roles therefore never combine into access that
neither grants alone. For example, Security (`alerts.view` on CCTV/access control) plus
Executive (all systems, dashboard only) does not open HVAC alerts. A missing scope row
grants no data access. `NULL` in one scope dimension means all values in that dimension, and
each building/system pair is checked together.

The fixed role catalogue in migration 017 is Administrator, Operation, Security,
Maintenance, Technical, and Executive. Incident acknowledgement and resolution use
separate permissions. Permission denials return 403. A known object that is outside
the caller's scope is concealed with the same 404 response used for a missing object.
An authorization database or audit write failure returns 503 (fail closed).

## Data filtering

Dashboard overview, summary, trends, equipment health, alert lists, and incident lists
require building/system selectors when a role has a restricted dimension. SQL readers
apply those selectors. Incident lists omit mixed-system incidents for a selected system.
`/dashboard/filters` only returns building/system pairs with actual assets allowed by
the role and hides global time extents and asset counts for restricted users.

Freshness and gap reads accept `system_type` in addition to the existing building and
record filters, and apply it in SQL through the asset's system type. Source liveness is
source-level, not per-system: one source can feed several systems, and its counts,
`last_error` and `connector_status` describe the whole source. It therefore has no system
filter, and users restricted to specific systems are denied it (fixed 2026-12-07; the
earlier text described a per-system liveness filter that was not implemented). The scope
check is route-aware: `requested_system(path, query)` returns a system only for routes whose handler
applies `system_type` in SQL (`SYSTEM_FILTER_ROUTES`), so for liveness a `system_type` query is ignored
and the pair check tests (building, no system): a user with all systems in one building and one system in
every building must pick that building, and gets 403 for any other or none (step 3c). Alert
stream replay has no safe building/system filter yet; users with restricted scopes are
denied access to it.

Restricted chat accepts only the deterministic, building-scoped `doors.after_hours`
and `devices.offline_frequency` paths. It does not invoke the language model or the
general SQL/question path for restricted users; unsupported or ambiguous questions
are rejected. The building is selected by the caller and checked against server-side
scope; the caller cannot authorize itself by naming a building.

The ingestion API remains separately authenticated with per-source API keys and its
existing source-to-asset mapping restrictions. It is deliberately excluded from the
user-role middleware.

## Audit and security boundaries

Each authenticated local-user API authorization decision is appended to the existing
`audit_log` as `api.access_granted` or `api.access_denied`, with actor, method, route,
permission and denial reason. This records authorization admission, not whether the
handler's later business operation succeeded. Login/session lifecycle auditing remains
in the auth service. Anonymous and invalid-credential denials are not written by this
middleware.

The legacy deployment bearer token remains a global service principal for compatibility
and is not restricted by per-user roles or building scopes. `ANZMA_AUTH_DISABLED=true` (accepted only with `ANZMA_ENVIRONMENT=local`; the import of `app.main` refuses it otherwise)
continues to bypass authentication and RBAC for development. These two settings must
not be treated as least-privilege operator accounts. Socket.IO delivery is filtered
per alert against the alert's database-derived building/system and the user's current
session, `alerts.view` permission, and current scopes. Session and role state are
rechecked when alert batches are delivered. Legacy service credentials and explicit
`ANZMA_AUTH_DISABLED=true` retain the prior global-delivery behavior.

## Unknown building codes and unmapped routes

A request for a route with no registered policy is denied with 403 `AUTH_FORBIDDEN` and an
`api.access_denied` audit row (permission recorded as `unmapped`). An unknown building code is
denied with the same 403 only for users without all-buildings scope, so restricted users cannot
tell an unknown building from one they may not see. This applies to query-string building
selectors (`requested_building`) and to the body selectors of `POST /chat` and
`POST /api/v1/analytics/execute`: for an unknown code the building id stays unset, so a restricted user
gets exactly the response for a known building outside their scope (same status, body and audit reason).

All-buildings users pass through to the handler, which answers in its own way: 400 `Unknown building_code`
or 200 with no items for the legacy `building_code` filter on `/api/v1/freshness`; `POST /api/v1/analytics/execute`
returns 422 `Unknown building_code`; `POST /chat` returns a 200 "cannot compute" answer, also for a user with
all buildings and all systems. This is accepted because these users could already tell known
from unknown codes before this rule (200 versus 403), and codes inside an all-buildings grant are in their scope.
Their unknown code is audited as `api.access_granted`; the handler's 400 is not audited.

"Unrestricted" means one role row that covers all buildings and all systems (`Authorization.is_unrestricted`).
Two partial rows never add up to it: a user with (building 7, all systems) and (all buildings, HVAC) is scoped.
Chat, `restrict_filter_options`, the alert stream, `/alerts/run` and `/admin/audit` use that test. Chat for an
unrestricted user passes `building_code` to the analytics tool; questions the older helpers answer (which cannot filter
by building) are refused with "building filter is not supported" when a building is chosen.

## Verification boundary

The automated role matrix and middleware tests are unit tests. They verify route-policy
coverage, role allow/deny decisions, resource concealment, socket alert-scope decisions,
chat routing and audit admission. They do not replace PostgreSQL integration tests
against a database with migrations 017/018 applied. Freshness SQL scope filtering and
end-to-end cross-building data isolation must be verified on a disposable database
before production rollout.
