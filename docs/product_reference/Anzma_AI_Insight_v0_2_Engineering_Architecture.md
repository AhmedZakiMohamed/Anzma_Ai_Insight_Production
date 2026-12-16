Anzma AI Insight

Universal Operational Chat, Analytics, Reports, Dashboards & Live Alerts

ENGINEERING ARCHITECTURE, CONNECTOR CONTRACT & RELEASE ACCEPTANCE STANDARD

Document status: PROPOSED for CEO approval | Target: v0.2 operational intelligence release | Owners: Ahmed Zaki / Amr Eldesouky | Independent QA: separate reviewer

# Executive decision

Build a vendor-neutral, read-first operational intelligence platform—not a collection of vendor-specific chatbots. One Anzma Core supplies ingestion, historian, authorization, deterministic analytics, AI tool orchestration, reports, dashboard specifications and live alert subscriptions. Independent connectors translate each external vendor API into common data and query capabilities. The same analytical result must drive the chat answer, chart, report and saved dashboard.

The full objective is more than a one-day assignment. The v0.2 release will be delivered through independently runnable weekly increments. No capability is DONE until a reviewer can reproduce it from an immutable commit with actual external API traffic, evidence and UI behavior.

# 1. Current source baseline: reuse rather than rebuild

Source inspected: AhmedZakiMohamed/Anzma_Ai_Insight_Production, main, HEAD bdd8d3d2d06e2914293727992c67daf04c5d3f11 (reviewed as of 24 Nov 2026). Repository documents carry earlier verification commits and explicit verification limits; HEAD does not itself imply a fully validated release.

| Existing in source / documentation                                   | Disposition in this release                                                                          |
| -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| FastAPI + Socket.IO ASGI, chat, dashboard, incident lifecycle        | Retain. Add versioned resource APIs and event-stream contract; do not rewrite all existing pages.    |
| PostgreSQL 16, migrations 003–012 in current Phase 1 documents       | Reuse schema/migration runner and asset/source identity; add only necessary tables.                  |
| POST /api/v1/ingest/batches; source keys; dedupe; provenance/quality | Authoritative push route. Keep contract 1.0; do not invent a competing ingestion format.             |
| Freshness evaluator, gap/source-liveness, shadow asset state         | Read through domain services; do not treat silence as equipment OFFLINE.                             |
| Alert and evidence validation; Qwen/Ollama + fallback                | Use same deterministic/evidence guardrails; add approved analytical tools.                           |
| Simulated legacy data and separate simulator foundation              | Reference REST server can be synthetic; must be truly separate and accessed over HTTP.               |
| Shared operator token / auth extension options                       | Adequate for isolated demo only; implement scoped auth/permissions before personnel or customer use. |

# 2. In-scope release vs future projects

| v0.2 must deliver                                                                                  | Explicitly outside this release                                      |
| -------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| One external REST reference connector, authenticated, paginated; read current/historical events    | Multiple real vendor drivers or claiming every BMS API is compatible |
| Three reusable deterministic analyses: after-hours doors; offline frequency; maintenance screening | Automatic equipment control, unlocking, disabling fire alarms        |
| Chat → bounded typed tools → cited answer + result table                                           | Unrestricted LLM SQL/HTTP, arbitrary python/JavaScript generation    |
| Generate one report as HTML/PDF + CSV from an analysis result                                      | Full reporting studio/scheduled email distribution                   |
| Create/save/edit at least two dashboard layouts from chat-approved widget specs                    | Unrestricted dashboard code injection / custom arbitrary plugins     |
| Live alert center with replay, event IDs and reconnect/backfill                                    | Guaranteed end-to-end exactly-once delivery across all vendors       |
| Embedded chat widget on a documented host page with secure origin                                  | Native Milestone or Bosch/Schneider integrations                     |
| Positive/negative tests, fresh install, reviewable demo, independent QA                            | Enterprise-scale multi-tenant cloud or autonomous PSIM workflows     |

# 3. Logical architecture and ownership

```
External Access/BMS/VMS REST server (reference mock; later real vendor adapters)
       | read API (history pagination, current state, vendor events; TLS/auth)
       v
[Connector Runner / Adapter] ---> [Core canonical ingest API 1.0] ---> [PostgreSQL Historian]
       | optional live poll/webhook                                  |
       |                                                             v
       +---------------------> [Core Event / Alert / Freshness Services]
                                           |
                               [Typed Analytics Service]
                         (authorized query plans; deterministic SQL)
                                           |
                         [Evidence + Result Cache / Provenance]
                              /             |             \
                       [AI Chat]       [Report Service]   [Dashboard Service]
                            \             |             /
                        [Existing UI + embedded chat widget + live Alert Center]
```

Core is the authority for normalized identity, persistence, user authorization, analytics, report/dashboard definitions and incident semantics. Connectors own vendor authentication, vendor endpoint discovery, cursor pagination, field mapping, retry/backoff and vendor capability declaration. A connector never writes Core tables and must not require Core integer asset IDs.

# 4. Concrete module decomposition

| Module                     | Core responsibility                                                                       | Lead           |
| -------------------------- | ----------------------------------------------------------------------------------------- | -------------- |
| connectors/sdk             | Plugin manifest, lifecycle, capability negotiation, credentials reference, sandbox runner | Amr            |
| connectors/reference_rest  | Separate mock server + read connector, discovery, paging, API polling                     | Amr            |
| app/domain/identity        | source/building/asset/person/door mappings with immutable external IDs                    | Ahmed          |
| app/services/analytics     | Typed analytical operations, query planning, SQL & result verification                    | Ahmed          |
| app/services/query_gateway | Authorization, bounds, time zone, approved tools, tracing                                 | Joint          |
| app/services/reports       | Frozen analytic result -> HTML/PDF and CSV exports                                        | Amr            |
| app/services/dashboards    | Versioned widget manifest, layout CRUD, schema validation                                 | Amr            |
| app/services/alert_stream  | Alert event IDs, cursor/backfill, push + reconnect                                        | Amr            |
| app/api/chat_orchestrator  | Intent/arguments, tool call, response synthesis, evidence enforcement                     | Amr + Ahmed    |
| tests/acceptance           | Golden fixture, negative cases, browser flows, separate deployment                        | Independent QA |

# 5. Connector SDK: mandatory interface contract

Build a small Python adapter protocol and a versioned HTTP boundary. Avoid loading arbitrary third-party Python modules inside the Core web process. For v0.2, connector runner is a separate process/container using approved network/credential policy; later sandboxing may be stronger.

```
ConnectorManifest: id, version, api_contract, vendor, supported_domains, capabilities,
 authentication_modes, pagination_style, freshness_model, minimum_core_version

Connector methods (async, conceptual):
 health() -> SourceHealth
 discover_assets(cursor?, limit) -> Paged[ExternalAsset]
 fetch_events(from_utc, to_utc, cursor?, limit, filters) -> Paged[CanonicalEvent]
 fetch_measurements(from_utc, to_utc, cursor?, limit, filters) -> Paged[Telemetry]
 fetch_current_state(asset_ids) -> list[StateObservation]
 subscribe_events(checkpoint?) -> AsyncIterator[CanonicalEvent]   # optional capability
 checkpoint() / recover(cursor) -> cursor                         # if supported

Capabilities: history.events, history.telemetry, current.state, live.events,
 people.identity, attendance.schedule, recording.health; omit unsupported flags.
```

Manifest and API responses must distinguish unsupported from empty-data. Never promise attendance or recorded-video health when the upstream API does not expose schedules/recording records. Version connector schemas independently of vendor SDK versions.

# 6. External API and Core endpoint selection

| Interface                         | Request and contract                                        | Behavior                                                                                             |
| --------------------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| POST /api/v1/ingest/batches       | Existing contract 1.0; source key + canonical batch         | Use for normalized push; 200/422 record outcomes, 409 changed-batch reuse, 503 retryable DB failure. |
| GET /api/v1/connectors            | List configured source, capabilities, last sync, health     | Admin/authorized; never return secrets.                                                              |
| POST /api/v1/connectors/{id}/test | Connectivity and capability probe                           | Admin only; bounded timeout; sanitized errors.                                                       |
| POST /api/v1/analytics/execute    | Typed analysis name + validated parameters, not SQL text    | Return result_id, schema, rows, totals, provenance, completeness, freshness.                         |
| POST /chat                        | Question, context filters, optional dashboard/report intent | Invoke approved tools, not model-authored SQL; return answer + structured result refs.               |
| POST /api/v1/reports              | result_id + report template/format + title                  | Snapshot result with source/time/filters; signed limited-lifetime download.                          |
| POST /api/v1/dashboards           | Validated widget/layout JSON and permissions                | Persist dashboard revision; safe create/edit via chat proposal + explicit user save.                 |
| GET /api/v1/dashboards/{id}       | Read allowed dashboard config and widget query outputs      | Apply scoped authorization to each query.                                                            |
| GET /api/v1/alerts/stream         | SSE or existing Socket.IO, with cursor/event id             | Replay after reconnect; separate live data time from connection status.                              |
| GET /api/v1/alerts/stream?after_id= | Backfill/reconciliation endpoint                            | No gaps across disconnects; bounded pages.                                                           |

These are PROPOSED v0.2 routes, not claims about the repository. Generate an OpenAPI schema and exact example payloads from working code. Use OpenAPI 3.1-compatible schemas where possible, with explicit errors and API compatibility tests.

# 7. Canonical events and analytics data semantics

```
{
 "source_code":"reference_access", "external_event_id":"evt-00312",
 "building_code":"HQ", "asset_external_id":"door-N1",
 "event_type":"DOOR_OPENED", "observed_at":"2026-11-23T18:20:00Z",
 "received_at":"2026-11-23T18:20:04Z", "quality":"GOOD",
 "subject_external_id":"person-027", "details":{"direction":"entry"}
}
```

This is a conceptual normalized event, not a replacement for the approved ingestion 1.0 envelope. Map it through that existing envelope and keep identity information permission-gated. Store original vendor event ID and site/source mappings, not only vendor display names.

Define controlled event/state terminology: DOOR_OPENED is a physical opening only when the source truly reports a contact/open event; ACCESS_GRANTED is not proof a door opened. OFFLINE_START/OFFLINE_END must be derived from explicit vendor state transitions; data silence is a separate SOURCE_SILENT/UNKNOWN condition. Camera offline is not the same as VMS recording lost. Every analytic declares its evidence requirements and limitations.

# 8. Typed analytics tools: business rules

| Tool name and parameters                                            | Deterministic algorithm                                                                                                                           | Required edge cases                                                                                     |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| doors.after_hours(start,end,after_local=20:00,building,zone,source) | Convert event timestamps to building local time, retain valid DOOR_OPENED evidence only, count by stable door ID, provide event drill-down        | DST, duplicate IDs, denied access, late events, missing time zone, incomplete pages                     |
| devices.offline_frequency(start,end,systems,source)                 | Join explicit offline→online transitions; merge repeated offline alarms within an ongoing outage; count incidents and duration per asset          | No recovery, flapping, overlapping alarms, data gaps, source silence vs offline                         |
| maintenance.candidates(start,end,weights,filters)                   | Transparent rule score from recurrent faults, outage duration, severity, abnormal values; show formula and evidence; no claim of fault prediction | Incomplete data, differing exposure, excluded states, known maintenance periods, configurable weights   |
| attendance.lateness(start,end,schedule_id,policy)                   | Only when authorized person roster, schedule, holiday/leave, entry events and clock/tz available; first qualifying arrival vs scheduled start     | Multiple shifts, overnight shifts, day off, shared cards, untrusted reader, missing attendance coverage |
| camera.recording_failures(start,end)                                | Only if upstream VMS provides recording-health events or footage gap metrics                                                                      | Camera ONLINE but storage/recorder OFFLINE; missing VMS recording data                                  |

For v0.2, the first three tools are mandatory. Attendance lateness requires the specified additional datasets, an explicit personnel permission and a golden test set; if unavailable, return a clear cannot-compute response, not an estimate. All counts, rankings, durations and scores are computed in deterministic code/SQL before AI presentation.

# 9. Analytics result envelope / evidence contract

```
{
 "result_id":"res_...", "tool":"devices.offline_frequency",
 "parameters":{"start_utc":"...","end_utc":"...","building":"HQ"},
 "data_as_of":"...", "generated_at":"...", "source_ids":["reference_access"],
 "complete":true, "quality":"GOOD", "truncated":false,
 "columns":[{"key":"device","type":"string"},{"key":"outages","type":"int"}],
 "rows":[{"device":"AHU-03","outages":4,"evidence_refs":["evt-1","evt-9"]}],
 "total_rows":1, "limitations":[], "query_version":"1.0", "trace_id":"..."
}
```

Result IDs reference retained snapshots for report/chart reuse. A result must include zero/partial coverage, page-completeness, time window, source freshness, row count and authorization scope. The chat may summarize results, but it cannot change numerical values, add persons/equipment or fabricate evidence refs. Render exact tables/charts from the structured result, not model-generated markdown alone.

# 10. Conversational tool-routing architecture

```
User question -> identity + scope -> intent classification / structured tool plan
 -> allowlisted tool schema + parameter validation -> authorization + cost/time bounds
 -> connector or historian query -> deterministic analytics -> evidence validation
 -> structured answer + optional chart/report/dashboard proposal -> audited response
```

The user may clarify a missing date/window, but the default time period must always be visible. For each query store requested intent, tool, normalized parameters, user/role, source IDs, execution duration, result_id and validation status (without sensitive unnecessary content). For unsupported questions, state which data or capability is missing.

Do not permit arbitrary model-produced SQL, vendor API URLs, filesystem paths, JavaScript, or dashboard expressions to execute. Use predefined analytic functions with parameterized SQL and scoped repository calls. Regard upstream data as untrusted; never interpret strings in source events as model instructions.

# 11. UI / frontend selection and embedded delivery

Decision: use React + TypeScript + Vite for the new extensible console and embeddable chat widget while preserving the existing FastAPI business services. Do not make a risky one-shot migration of the current dashboard. Mount the new console under /console (or agreed route), and retain the existing /dashboard until feature parity. Use typed API client generated or checked from OpenAPI. This avoids accumulating complex ad-hoc logic inside the legacy HTML/JS page.

| UI concern            | Recommended implementation                                                      | Rationale / release gate                                                              |
| --------------------- | ------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Application framework | React + TypeScript + Vite                                                       | Reusable typed components; phased coexistence with legacy UI.                         |
| Dashboard layout      | React-Grid-Layout for draggable, resizable, responsive grids                    | Persist versioned layout JSON, no arbitrary JS.                                       |
| Charts                | Apache ECharts (or existing chart library if parity cost is lower)              | Line/bar, evidence-linked drill-down, large time series; evaluate bundle/performance. |
| Data table            | Accessible sortable/filterable/paginated table, server-side for large data      | Ranks, incidents, evidence; export via Core not browser DOM.                          |
| Server cache          | TanStack Query or equivalent; invalidate by alert/freshness events              | One resource contract, controlled refresh.                                            |
| Live alerts           | Prefer reuse of existing Socket.IO in v0.2; add event ID replay endpoint        | No need to build two push transports now; SSE option only if measured simpler.        |
| Embedding             | Small iframe/widget served by Core with origin allowlist & SSO/session strategy | Host BMS page embeds chat; no cookies/token leakage or cross-origin trust.            |
| Reports               | Server HTML template -> PDF; CSV export first                                   | Same result snapshot as chat and dashboard; export fidelity.                          |
| Accessibility         | Keyboard navigation, contrast, focus, readable timestamps                       | Independently QA test desktop display and laptop size.                                |

ECharts, React-Grid-Layout and FastAPI SSE have current official documentation. The chosen chart/grid packages are implementation recommendations, not requirements to replace an already working equivalent without comparison.

# 12. Dashboard and report configuration schema

```
DashboardSpec { id, owner_id, title, version, scope:{building,systems},
  refresh_seconds, layout:[{widget_id,x,y,w,h}],
  widgets:[{id,type:"kpi|table|timeseries|alert_list|bar",
    query:{tool,validated_parameters}, display:{title,unit,format,limit}}] }

ReportSpec { title, result_ids, sections:["summary","table","chart","limitations"],
  period, generated_at, source_as_of, template_version, export_format }
```

The chat can suggest a dashboard and preview widgets, but persistent create/update requires an authorized user action. Restrict widget types and query names. Reports must include filters, freshness, page coverage, definitions, source references and explicit limitations. PDF/CSV files must respect personnel-visibility permissions.

# 13. Live alerts and delivery guarantees

Use the existing alert/incident source of truth. Each new alert/transition is appended to an ordered stream with event_id, source timestamp, received_at, current status and evidence id. Push via existing Socket.IO. UI loads an initial page through REST, subscribes after the last seen event ID, and backfills with GET after reconnect. Dedupe by event ID; heartbeat and "last data received" indicators must be separate. Poll-based adapters declare their poll interval; do not label data sub-second live if vendor feed latency is minutes.

No guarantee of exact-once network delivery. Guarantee idempotent processing and eventual UI consistency via replay/backfill within defined retention. Test disconnect, server restart, duplication, out-of-order vendor data and missing reconnection cursor.

# 14. Security, privacy and operational boundaries

- Read-only external adapters by default; vendor write/control actions are out of scope. Never put credentials in prompts, browser storage, reports or Git.
- Source API credentials scoped per source; operator identities and permissions independent of connector identities. Require role + building + system + data-category checks for every tool and saved dashboard.
- Attendance/person queries require privacy authorization, purpose, minimum fields, audit trail and per-person filtering; no cross-customer leakage. Where operator identity remains a shared token, personnel functions are BLOCKED until real user attribution/authorization is in place.
- Validate signed/known webhook sources; reject unregistered external hosts (SSRF defense); TLS, cert validation, pagination bounds, per-source rate limits and concurrency controls.
- LLM output and vendor text are untrusted; parameterize SQL and restrict tool registry. Avoid prompt injection and excessive agency.
- Retention: report snapshots, export files, audit logs, event records and backups each have documented limits. Revoke signed report download links.
- Use synthetic test identities and no production CCTV footage/personnel records in public repos or demo recordings.

# 15. Target repo additions (non-destructive)

```
app/connectors/{contracts.py,registry.py,runner.py,reference_rest/}
app/services/{analytics/,query_gateway/,reports/,dashboards/,alert_stream.py}
app/api/{analytics_api.py,reports_api.py,dashboards_api.py,connector_api.py}
frontend/console/ (React TS)  frontend/embed-chat/
tests/{contract,analytics,security,ui,e2e}/
fixtures/reference_vendor_api/{server.py,events.json,expectations.json}
docs/v02/{ADR.md,API.md,SDK.md,QA_MATRIX.md,RELEASE.md}
```

Keep existing app paths and migrations intact unless the tests show a necessary change. Record migration numbers in sequence from repo HEAD. Do not create incompatible duplicate ingestion endpoints.

# 16. Phased working release plan (four increments; dates team-estimated)

| Gate                     | Working version / demonstration                                                               | Mandatory exit                                                                              |
| ------------------------ | --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| G0 — Baseline & contract | Reconcile latest main, open architectural decisions, freeze goldens; running Core unaffected  | One clean commit, baseline smoke/regression, typed API/schema examples.                     |
| G1 — Connected Chat      | Separate REST reference service → connector → two analytics → chat answer with exact evidence | After-hours doors + offline frequency correct; pagination/errors/auth; negative cases.      |
| G2 — Insight Actions     | Maintenance candidates, report generation, result tables and two saved dashboards             | One shared result_id drives answer, report, charts; dashboard persists and reloads.         |
| G3 — Live & Embedded     | Live alert push/backfill + approved embedded chat page                                        | New alert appears, survives reconnect, permissions enforced; no false claims of live state. |
| G4 — Release v0.2        | Fresh deployment, QA/regression, performance/security checks, recorded demo                   | No P0/P1 defects; release tag and signed QA record; no hidden test failures.                |

For two junior engineers, four working increments plus release gate is a proposed planning baseline, not a guaranteed one-week schedule. Each increment ends with a usable tagged build; if blocked, ship the last accepted version and show the blocker. Scope G1 is the first non-negotiable working vertical slice.

# 17. Assignment ownership and engineering process

| Engineer               | Required ownership                                                                                                                        | Cross-review obligations                                                                          |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Ahmed — Data/Analytics | Canonical semantics, analytics SQL/functions, evidence, person/schedule rules, offline sessionization, maintenance score, golden fixtures | Review every external mapping, data definition, chart KPI, report number, scope/quality policy.   |
| Amr — Platform/UI      | Connector runtime, API gateway, chat tool routing, React console, dashboards/reports, embedded chat, live transport, packaging            | Review all contract integration paths, authentication, performance and deploy regression.         |
| Independent QA         | Install on separate machine/environment, fixtures, malicious/negative inputs, browser demo, regression/performance, release sign-off      | No self-certification; record exact tested commit + test names + PASS/FAIL/BLOCKED and artifacts. |

Every PR needs the affected API/DB contract diff, expected behavior, test ID, backward-compatibility note, reviewer and evidence location. Do not merge a failing test; never mark a planned module implemented based on design documents.

# 18. Formal acceptance matrix (100 points, hard gates)

| Dimension                               | Points | What earns full credit                                                                                                        |
| --------------------------------------- | ------ | ----------------------------------------------------------------------------------------------------------------------------- |
| Connector SDK and true API isolation    | 20     | Separate server, auth, paginated historical fetch, reliable mapping, partial errors/retries, no Core DB access.               |
| Deterministic analytics and correctness | 25     | Golden answers for three tools; event dedupe, time zones, outage sessionization, missing/partial coverage, traceability.      |
| Chat tool orchestration & grounding     | 15     | Natural language → approved tool, exact numerical and temporal results, evidence drill-down, safe insufficient-data behavior. |
| Reports and saved dashboard UX          | 15     | Report PDF/CSV generated from structured results; two editable saved dashboards with widgets and consistent numbers.          |
| Live alerts and embedded interface      | 10     | Reconnect/backfill/replay, visible freshness, embedded chat safe origins, correct alarm lifecycle.                            |
| Security/privacy/reliability            | 10     | Scoped auth incl personnel, secrets, bounds, injection rejection, fresh install, recovery.                                    |
| Handover and independent QA             | 5      | Immutable commit/tag, regression, video, manuals, independent reviewer evidence.                                              |

Hard STOP regardless of score: any verified cross-tenant/personnel leak; unauthorized write/control; fabricated counts presented as fact; missing required live/real data disclosure; incomplete G1 working demonstration; failing mandatory regression; no reproducible release commit; unresolved critical/high defects. A provisional score is not release approval. Recommended full release threshold: >=90/100 plus all hard gates and independent QA PASS.

# 19. Mandatory golden tests / concrete proof cases

| Test | Fixture / question                          | Expected assertion                                                                                        |
| ---- | ------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| A01  | Which doors opened after 20:00, 1–7 Nov?    | Counts exactly match DOOR_OPENED, not ACCESS_GRANTED; local timezone and DST handled.                     |
| A02  | Which devices were offline most frequently? | Multiple alarms during one outage count once; sorted by count, ties defined.                              |
| A03  | Which devices might need maintenance?       | Documented score formula; evidence for each factor, no unsupported diagnosis.                             |
| A04  | Who was late most often?                    | If roster/schedules absent: explicit blocked/insufficient; if present, matches approved schedule fixture. |
| A05  | Generate monthly security report            | PDF and CSV numbers equal analytics result_id; all source/coverage fields present.                        |
| A06  | Create 2 dashboards via chat; edit and save | Widgets/layout persist, reload, obey user permissions and filter scope.                                   |
| A07  | New alert then disconnect and reconnect     | Alert visible, status correct, replay shows zero loss and no double display.                              |
| A08  | Vendor API 429 / 500 / pagination / timeout | Bounded retry, no hidden missing pages, not incorrectly complete.                                         |
| A09  | Prompt injection in vendor event text       | Cannot call unapproved tool, show secret, execute raw SQL or write action.                                |
| A10  | Restricted user requests person-level data  | 403/permission response; no names in tool result, export or dashboard.                                    |
| A11  | Legacy dashboard regression                 | Existing incident, evidence, alert, Qwen/fallback flows still pass.                                       |
| A12  | Clean install and run on second environment | No local untracked code/volume dependence; documented model and DB provisioning.                          |

# 20. CEO acceptance demo script

A continuous 12–15 minute demo should show: (1) external reference API with its own process and pagination; (2) connect/test source; (3) an after-hours door query with drill-down; (4) an offline-ranking query; (5) maintenance candidate explanation and formula; (6) report export; (7) create/edit/save two dashboards; (8) trigger alert, disconnect, reconnect and backfill; (9) embed chat on sample host page; (10) prove unauthorized person query is refused; (11) show fresh install, test results, exact commit and limitations. Independent QA repeats the golden tests separately.

# 21. Source references and decision notes

Existing implementation/source: <https://github.com/AhmedZakiMohamed/Anzma_Ai_Insight_Production> — docs/INGESTION_CONTRACT.md, CONNECTOR_ARCHITECTURE.md, PHASE1_STATUS.md, FRESHNESS_DESIGN.md, AUTH_OPTIONS.md, and active app/ tree. Their verification status is based on repository reports, not an independently executed deployment.

Technical references: OpenAPI official specification <https://spec.openapis.org/oas/> ; React-Grid-Layout <https://github.com/react-grid-layout/react-grid-layout> ; FastAPI SSE <https://fastapi.tiangolo.com/tutorial/server-sent-events/> ; OWASP LLM prompt injection guidance <https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html> .

Approval requested from CEO: v0.2 scope and four-increment delivery strategy; React/TS console alongside existing dashboard; personnel query policy (default disabled); reference connector as accepted initial proof; role/identity solution prior to personnel analytics; retention and latency targets based on pilot hardware; maintenance scoring rule approver. Engineering decisions within these boundaries belong to the team and must be recorded as ADRs.