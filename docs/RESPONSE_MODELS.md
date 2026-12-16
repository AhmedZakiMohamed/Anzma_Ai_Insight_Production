# Response models of the operational routers (OpenAPI typing)

Batch 2 of the response models (batch 1 is the identity and dashboard-builder routers, see `docs/ADMIN_API.md`, "Typed responses"). The
models are in `app/api/operational_response_models.py` and are attached with `response_model=` to the routes below. **They type the OpenAPI
document and nothing else: the JSON a route returns is byte-for-byte what it returned before** (same keys in the same order, same nulls, same
timestamp text, same status codes). The box contracts and the handlers are unchanged; handlers still return the box's plain dict.

## Routes covered

| Area | Routes | Models (`...Response`) |
|---|---|---|
| Incidents | `GET /incidents`, `GET /incidents/{id}`, `GET /incidents/{id}/evidence`, `POST /incidents/{id}/status` | `IncidentList`, `IncidentDetail` (also the status move), `IncidentEvidence` |
| Alerts | `GET /alerts`, `GET /alerts/{id}`, `POST /alerts/{id}/explain`, `POST /alerts/run` | `AlertList`, `AlertDetail`, `AlertExplain`, `AlertDetect` |
| Dashboard | `GET /dashboard/filters`, `/summary`, `/overview`, `/trends`, `/equipment-health` | `DashboardViewFilters`, `...Summary`, `...Overview`, `...Trends`, `...EquipmentHealth` |
| Freshness | `GET /api/v1/freshness`, `/sources/liveness`, `/data-gaps` | `Freshness`, `Liveness`, `DataGaps` |
| Analytics | `POST /api/v1/analytics/execute` | `AnalyticsExecute` |
| Chat | `GET /chat/questions`, `POST /chat` | `ChatQuestions`, `ChatAnswer` |
| Public auth | `POST /auth/login`, `/auth/session`, `/auth/logout`, `/auth/forgot-password`, `/auth/reset-password`, `/auth/accept-invite`, `/auth/change-password` (`AuthStatus`) | `AuthLogin`, `AuthStatus`, `AuthForgotPassword` |
| Shell | `GET /health`, `GET /ready` | `Health`, `Ready` (and the 503 of `/ready`) |

**Still untyped, on purpose:** `POST /alerts` and `POST /events` (legacy manual writes), `/api/v1/ingest/*` (its own versioned envelope),
`GET /api/v1/alerts/stream` and `/stream/latest` (replay cursor and live feed), `POST /api/v1/connectors/test-connection`,
`PUT /api/v1/dashboard/layout/default/{role_id}`. `tests/unit/test_response_models_ops_openapi.py` pins this list.

## Rules the models follow

* Every model has `extra="allow"` and keeps the handler's key order, so a key a box adds later is passed through, not dropped.
* A field is required when the producer always emits the key, `T | None` when the value can be null. There are **no defaults** (a default would
  add a key to bodies that do not carry it) and the routes never use `response_model_exclude_none` / `exclude_unset`. A key that only some
  replies carry (for example `session_state` of a chat answer, `door` / `device` of an analytics row) is listed in the schema as optional and
  is not a field.
* A response model is checked at run time: **a reply that lacks a required key is a 500**, not a quietly different body. When a box adds or
  drops a key, change the model in the same step. The test doubles use `tests/fakes/wire_shapes.py` (the smallest valid shapes), not stubs.
* Timestamps are `string` + `format: date-time` and are written exactly as the handler or `jsonable_encoder` wrote them (`+00:00` or `Z` per
  route, as before). Numbers that can be `int` or `float` are `number` (pydantic must not turn `3` into `3.0`).
* Polymorphic parts are free-form with the known keys in the description: stored evidence rows (`events[]`), explain `recommendations[]`,
  analytics `rows[]` / `canonical_values`, chat `result` / `session_state`, liveness `connector_status`.
* The sign-in routes return a `JSONResponse` (they set a cookie), and so do the error paths: FastAPI never validates a returned `Response`, so
  those are typed for OpenAPI only. `POST /auth/forgot-password` is documented as `202` (its success answer was always 202; its 400 / 413 / 429 refusals are not modelled); `/ready` documents its `503`.

## What the analytics and liveness samples did not show

The redacted real samples (`frontend/contract/samples/real/`) have no `doors.after_hours` row and no source-liveness item. Their shapes come from
the code: `canonical.legacy_result_from_envelopes` (rows, `canonical_values`) and `freshness_api` (liveness items). The tests build them with the
real producers and pin them. Differences to know about: a doors **row** carries `building`, `asset_code`, `observed_at_utc` and `canonical_values`,
which the result's `columns` list does not declare; `observed_at_local` has no offset while every other timestamp is UTC; rows of the legacy result
carry `event_id` / `source_event_id` / `source_code` on their `evidence_refs`, the refs inside `canonical_values` do not.

## Secrets and links in these responses

No in-scope body carries a token, password or one-time link. The session token is only in the `Set-Cookie` header of `POST /auth/login` and
`/auth/session` (HttpOnly). The account links (`invite_url` / `url` with `#token=`) belong to the admin routes of batch 1 (open decision in
`docs/ADMIN_API.md`). Free text that passes through unfiltered and could hold whatever a connector wrote: `last_error` (cut to 500 characters)
and `connector_status` (up to 8 KiB) of `GET /api/v1/sources/liveness`. Alert evidence `details` are filtered to a safe key list by the engine.

## Tests

* `tests/unit/test_response_models_ops_characterisation.py`: status code and exact bytes of every route, written before the models. The payloads
  come from the real producers where no database is needed (explain, analytics results of each type, chat replies).
* `tests/unit/test_response_models_ops_openapi.py`: which route answers with which schema, the untyped list, unchanged request bodies, optional
  keys, and the redacted real samples fitting the models.
* Run with the rest of the fast suite: `python -m pytest -q tests/unit tests/contract`.
