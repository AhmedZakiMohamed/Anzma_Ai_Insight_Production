# Work order: finish the Discovery box (slices 2b, 3, 4, 5)

Date: 2026-12-20. Status: APPROVED by the owner (Amr) as the plan to follow; each step still needs the owner's OK to start. Drafted by the work-organizer agent from the code and docs, checked against the CEO sources by the spec-guardian agent. Labels: [verified] read in a file, [assumed] not checked, [proposal] suggestion.
Design: `docs/plans/specs/discovery/discovery-box-design.md` (roles, goals, decisions table). Contract: `docs/INGESTION_CONTRACT.md` section 11.2.

## State now
- Slice 1 (Discovery box: tree, run diff, every gap reason per node, auto-approval audit line, migration 027): built, tested on real PostgreSQL, pushed.
- Slice 2a (inventory/1.2 raw tree: SDK, EBO and BACnet raw nodes, Core acceptance and storage, migration 028, Discovery adapter): built; unit and contract 2693 passed / 117 skipped / 0 failed; runner `anzma-boxes-v12` green (migration 028 applied on PostgreSQL).

## Owner decisions that bind this work order
1. Workflow: discovery runs automatically at client setup and again whenever the client changes a system or something in the dashboard. Discovery tells the connector to read all systems and database information; the connector returns the result to Discovery; Discovery stores it through Core (Ingestion box public method); Core analyses; the dashboard shows it. All automatic.
2. Core uses a separate discovery-only token toward the runtime (never the operator control token).
3. Core reaches the runtime over TLS on the internal network.
4. First discovery starts automatically when an instance runs and no discovery exists; if the runtime is down, retry with backoff.
5. No `discovery_attempts` table (no migration 029); failures are retried automatically and shown on the source-health node (a failed discovery must never look healthy).
6. Source-to-runtime-instance link lives in Core config.
7. Mapping approval = option A: auto-approve high-confidence, non-safety mappings with an audit line; the rest show as needs review and stay out of KPIs until confirmed; safety-relevant points (fire, life-safety, emergency power, access doors) always need review; a minimal approve/reject step (no free-form editing) is added inside slice 3. Customer wording: "automatic discovery, guided review".
8. Raw tree travels: connector returns it to Discovery; Discovery stores it via a new additive Ingestion public method (trusted internal caller); one validator, one write path. Ahmed gets a notice (his box).
9. Indexing for fast tree reads is handled in slice 4; the Core-to-runtime link stays TLS.
Earlier owner decisions still apply (connector is a passive translator for all protocols, Discovery reads/maps/classifies, gaps shown, re-run diff, DB discovery = catalogue only, chat only through a typed Core tool, no demo data).

## Spec-guardian recommendations (owner accepted A; others recommended, not yet decided)
Customer wording "automatic discovery, guided review"; DB-schema discovery stays in slice 5 with its own security review; paging inside the runtime and a 50,000-node cap with a clear "site too large" state; add gap states `unsupported` and `source_silent` separate from `no_data`; status label "built, fixture-tested, not accepted" until real external traffic; EBO phase position waits for the owner's new plan.

## Rules for every step
One step = one reviewable change. Docs/contracts first, tests first. Implementers write files with Bash+python (the Edit/Write tool is mis-targeted). No commit or push without the owner's OK. Docker only through the isolated runner and only when the owner says. Black-box rules (public api.py + CONTRACT_VERSION, errors.py, private impl, SQL only in the DB box, allowlist only shrinks). Connectors never import app/. Read-only toward customer systems. No goldens re-recorded without the owner's decision. Each step is audited by work-auditor; security-sensitive steps also by security-reviewer.

## Slice 0
| # | Agent | Task | Done when | Status |
|---|---|---|---|---|
| 0.1 | qa-gatekeeper | Record the migration 028 runner result | run `anzma-boxes-v12`: DONE failed=0, 26/26 exit 0, 028 applied | DONE |
| 0.2 | owner | Commit slice 2a | git log shows it | in progress |
| 0.3 | spec-guardian | Check plan against CEO sources | report with conflicts | DONE (see decisions) |
| 0.4 | plan-keeper | Write decisions into design doc + Log | decisions table present | DONE (table added 2026-12-20) |

## Slice 2b: runtime discover call and ConnectorGateway
| # | Agent | Task (one deliverable) | Done when | Depends on |
|---|---|---|---|---|
| 2b.1 | connector-engineer | Docs first: capability, the one runtime route, discovery token, snapshot returned in the reply, limits, shared network namespace | docs only in `git diff --stat`; exact routes, status codes, error codes, limits | 0.2 |
| 2b.2 | connector-engineer | SDK capability `discovery.raw_tree` with `discover_nodes(cursor, limit)`, conformance rule, BACnet declares it | new SDK tests pass, existing suites green | 2b.1 |
| 2b.3 | connector-engineer | EBO public `discover_nodes` over the existing walk | paged result equals `raw_nodes()`; resumed cursor gives `parent_unlisted` and incomplete | 2b.2 |
| 2b.4 | connector-engineer | Runtime discovery walk: one bounded read-only walk per instance building an InventorySnapshotV12 (rate ceiling, deny list, no BACnet address) | full walk complete + valid hash; failed page incomplete; over 50,000 nodes refused; time limit | 2b.2 |
| 2b.5 | connector-engineer | ONE blocking route `POST /v1/instances/{id}/discover` returning the snapshot in the reply; discovery token valid only there and on livez; 10-minute gap; audit line | discovery token refused on every other route; operator token unchanged; 429 limiter kept; one response for a bad length | 2b.4 |
| 2b.6 | software-engineer | Compose: runtime shares the api network namespace (`network_mode: service:api`); one-file read-only discovery-token mount for api; runtime stays on loopback | compose + doc diff; `ANZMA_CORE_URL` set to `http://127.0.0.1:8000`; plain HTTP beyond loopback still refused; a restart test (restart api, runtime restarted with it); a health check that proves Core is reachable from the runtime; port clashes checked (8000, 18111, 18113) | 2b.5 |
| 2b.7 | software-engineer | Config box settings: runtime URL (loopback), token file, source map with connector_id, timeout (at least walk limit + 60 s) | invalid values give a fixed message with no path or secret; version bump | 2b.1 |
| 2b.8 | software-engineer | Ingestion box: trusted inventory store behind its own factory (only `app/shell/container.py` builds it; not on `IngestAPI`); MINOR bump; notice to Ahmed first | contract + fake updated; test that no `app/api` module imports it; no route or golden change | 2b.1 |
| 2b.9 | software-engineer | Discovery private `ConnectorGateway` (one method) + `HttpConnectorGateway` (loopback URL, no redirects, bounded reply, token never logged) | stub-server tests; box-boundary test green | 2b.5, 2b.7 |
| 2b.10 | software-engineer | Discovery `discover_now` (one attempt; checks; store from held copy on store failure), `discovery_state`, `sources_due`; fixed 5-minute retry; Discovery MINOR bump | fake-gateway tests incl. runtime down and store-only retry | 2b.8, 2b.9 |
| 2b.11 | software-engineer | Install trigger: start automatically when an instance runs and no discovery exists; no demo data written | tests: no run starts one; runtime down retries | 2b.10 |
| 2b.12 | qa-gatekeeper | Runner run (owner says when): extended runtime-to-Core e2e with BACnet simulator | log exit 0; stored run with node_count > 0 and a no_data gap | 2b.11 |
| 2b.13 | security-reviewer | Whole-slice review: token separation, shared-namespace exposure, no control path, no secrets in logs, fixed URL from config | no High/Critical open | 2b.11 |
| 2b.14 | qa-gatekeeper | Slice PASS/FAIL | verdict with commit and counts | 2b.12, 2b.13 |

**Steps 2b.7 and 2b.9 status (2026-12-20): built with fakes only, awaiting audit.** Config 2.3.0 settings (`app/boxes/config/impl/settings.py`) and `HttpConnectorGateway` (`app/boxes/discovery/impl/gateway.py`); tests `tests/unit/test_discovery_settings.py`, `tests/unit/test_discovery_gateway.py`. Deviation from the design: an `https://` runtime URL is also accepted (http only on loopback). Details: design doc, same heading.

**Steps 2b.10 / 2b.11 status (2026-12-20): built (Discovery 1.3.0), awaiting audit; fakes only.** `impl/attempts.py`, tick in `app/shell/app.py`, tests `tests/unit/test_discovery_attempts.py`. Install trigger = 'no run' only; the runtime-restart trigger is not built (no gateway call for `started_at`). 2b.12 (runner run) not done.

**Step 2b.8 status (2026-12-20): built, awaiting audit.** `trusted_inventory_store` (Ingestion 1.5.0, not on `IngestAPI`, built only in `app/shell/container.py`), the four trusted-path checks in `app/boxes/discovery/impl/trusted.py`, tests `tests/unit/test_trusted_inventory.py`. Fakes only; no database run. The notice to Ahmed is still the owner's to send. Discovery's own MINOR bump stays with 2b.10.

**Step 2b.1 status (2026-12-20): docs rewritten to the SMALL design (owner choice), awaiting audit.** Files: `docs/RUNTIME_DEPLOYMENT.md` (section 8), `docs/CONNECTOR_ARCHITECTURE.md` (C6, section 12), `connectors/sdk/README.md`, `docs/INGESTION_CONTRACT.md` (section 11.2), `docs/plans/specs/discovery/discovery-box-design.md` (section "Runtime discover call and the connector gateway"). Open owner questions O1 to O6 are written out in that design doc, section 12. Slice 2b has no TLS, listener or job-store step.

## Slice 3: classification, matching, metric suggestions, approve/reject

**Steps 3.6 to 3.8 status (2026-12-20): built with fakes only, awaiting audit (Discovery 1.4.0, no migration).** Classification runs after each successful `discover_now`; `latest_tree(view=physical|logical)`. 3.7 needs no `discovery_links` table and 3.8 derives no links beyond the stated parent and source membership: the raw nodes carry no stated feeds/serves relation (adapters parked). Design doc: "Automatic classification and the two views".

**Slice 3 status (2026-12-20): built with fakes only, awaiting audit; steps 3.14 and 3.15 (runner) not done.** Done as one change instead of the step order: rules (3.5), migration 029 (3.4, 3.9), proposal storage, matching (3.10), metric suggestions (3.12), `classify_latest` / `proposals` / `decide` (3.6, 3.13 without the route). Not done: rules document and fixtures files (3.1, 3.2: the rules live in `impl/classify.py` and tests), links (3.7, 3.8), the route and permission (slice 4), automatic call after a run. Details: design doc, "Classification, matching and review".
| # | Agent | Task | Done when | Depends on |
|---|---|---|---|---|
| 3.1 | iot-engineer | Rules document `docs/plans/specs/discovery/classification-rules.md`: kinds, rule table per protocol, confidence per rule, safety-relevant list, what each protocol really exposes about links | each rule has id, signal, kind, confidence, fixture example; claims marked spec or unverified | 2b.1 |
| 3.2 | iot-engineer | Synthetic fixtures (single building, multi-building BMS, empty folders, odd names, cycles) with expected kinds | expected kind and confidence per node | 3.1 |
| 3.3 | software-engineer | Docs first: Discovery contract (rule_id, review_status auto_approved / needs_review, kind vocabulary, threshold, safety exception) | docs only | 3.1 |
| 3.4 | software-engineer | Migration for kind, rule_id, review_status (static test; verify_schema) | migration test passes | 3.3 |
| 3.5 | software-engineer | Pure rules engine `impl/classify.py` + `impl/rules.py` | every fixture gives the expected kind; deterministic; no node dropped; unknown = unclassified, needs review; safety points always need review; no model or network import | 3.4 |
| 3.6 | software-engineer | Wire classification into the run; audit counts per kind | box tests updated | 3.5 |
| 3.7 | software-engineer | Docs first then migration: `discovery_links` and physical/logical view rules | static migration test | 3.6 |
| 3.8 | software-engineer | Link derivation (stated or deterministic only) and `latest_tree(view=...)` | no link invented without a rule | 3.7 |
| 3.9 | software-engineer | Docs first then migration: match proposals to buildings/assets; notice to Ahmed before code | docs + migration test; owner confirms the notice | 3.6 |
| 3.10 | software-engineer | Matching engine (reads through the DB box; proposals only unless the owner decides otherwise) | exact match 1.0; no match = unmatched; two candidates = needs review; cross-building rule respected | 3.9 |
| 3.11 | iot-engineer | Metric suggestion rules (unit + type + name to metric) | each rule cites the canonical unit; no rule = no suggestion | 3.1 |
| 3.12 | software-engineer | Metric suggestions stored as proposals, never written into a Site Mapping | suggestion set equals fixtures; mapping engine not called | 3.11 |
| 3.13 | software-engineer | Minimal approve/reject for needs-review items (route policy, audit; no free-form edit) | tests: only authorised roles; audit line; rejected items stay visible | 3.6 |
| 3.14 | qa-gatekeeper | Runner run: new migrations + classification integration test | exit 0, migrations idempotent | 3.13 |
| 3.15 | qa-gatekeeper | Slice PASS/FAIL | verdict | 3.14 |

## Slice 4: dashboards, alerts, freshness read the tree; routes with scope (4.4 to 4.18 replaced 2026-12-21 by step A, owner option C)
| # | Agent | Task | Done when | Depends on |
|---|---|---|---|---|
| 4.1 | software-engineer | Docs first: routes under `/api/v1/discovery/` (sources, tree?view=, gaps, runs, diff), permission and scope rule, `docs/PERMISSION_COVERAGE.md` | docs only; no-oracle 404 stated | 3.15 |
| 4.2 | software-engineer | RBAC route-policy rows (Ahmed's file: notice first) | policy tests; unknown routes denied | 4.1 |
| 4.3 | software-engineer | Thin router `app/api/discovery_api.py` + wiring | in-scope 200; out-of-scope = unknown = 404; paging bounded | 4.2 |
| 4.4 | software-engineer | Docs first for step A (estate view, empty site, no-seed install): design doc section "Step A: estate view and empty site", planned rows in `BLACK_BOX_ARCHITECTURE.md` and `PERMISSION_COVERAGE.md` | docs only; owner answers O-A1 to O-A7. STATUS: docs written 2026-12-21, awaiting the owner's OK | 4.3 |
| 4.5 | software-engineer | Empty site: `overview`, `trends`, `equipment_health` answer 200 with `window: null` and empty payloads; `filters` catches the empty extent (DB box, one line); Dashboards 2.0.0; `window` optional on 3 response models. Notice to Ahmed FIRST (static page, models, React console) | the four routes answer 200 on an empty database and 503 only for a database failure; existing goldens for the SEEDED database byte-equal; contract tests, fake and OpenAPI tests updated; no golden edited | 4.4, owner O-A6 |
| 4.6 | software-engineer | Client-install database: split `db/init/anzma_schema_and_seed.sql` into `anzma_schema.sql` (schema + reference data) and `anzma_demo_seed.sql`; base compose mounts the schema only, new overlay `docker-compose.demo-seed.yml`; update the tests, `docker-compose.test.yml`, `run_integration.sh`, `install_demo.ps1` and the doc references listed in design section A.4 | every reader in the A.4 table updated; characterisation suite unchanged on the seeded stack; a throw-away database built from both files equals the old one (row counts, same sequences) | 4.4 |
| 4.7 | qa-gatekeeper | Runner run (owner says when): seeded stack (existing suites) and a NO-SEED `anzma-boxes-*` stack (migrations apply, the four dashboard routes answer 200 empty, no demo row exists) | exit 0 and the counts of demo tables are 0 on the no-seed stack | 4.5, 4.6 |
| 4.8 | software-engineer | `scripts/create_building.py --code --name` (a client install has no building and `provision_runtime_source.py` refuses an unknown one) | idempotent; refuses a bad code; unit tests | 4.6, owner O-A3 |
| 4.9 | software-engineer | Discovery `source_health(source_code)` owns the single `healthy` rule (1.6.0, MINOR); `/gaps` calls it | `GET_api_v1_discovery_source_gaps.json` golden byte-equal; never_run / retrying / failed / unverified are never healthy (tests) | 4.4 |
| 4.10 | software-engineer | Estate view (replaces the old 4.4 and 4.5): matrix edge `dashboards -> discovery` (if the owner agrees), Dashboards `estate_overview` and `estate_nodes`, router `app/api/estate_api.py`, two `rbac._POLICIES` rows (notice to Ahmed first), Container wiring; counts from the Discovery public API only; no table, no Core row | counts equal Discovery's on fixtures; a failed, partial or unverified discovery is never healthy; never_run answers 200 `insufficient data`; scope tests (several buildings, system-only role 403, out-of-scope 404 identical to unknown, auth off); allowlist not grown | 4.9, owner O-A1, O-A6 |
| 4.11 | security-reviewer | Review of the estate routes: scope per source, `multi_building` (O-A5), untrusted text, no oracle, caps, fixed error text | no High/Critical open | 4.10 |
| 4.12 | software-engineer | Gap states `unsupported` and `source_silent` (the engine has no signal yet) and the index for tree reads (old 4.6). PARKED until the owner says; not part of step A | tests; freshness goldens unchanged | 4.10 |
| 4.13 | console-engineer (or Ahmed, O-A4) | Estate panel on the manager's dashboard: structure, asset list, "no data" marks with the two meanings worded apart, health, honest empty state, "No data yet" state for `window: null`; text rendered as plain text | renders a fixture-backed API; no demo data on screen | 4.10 |
| 4.14 | chat-orchestrator | Chat consistency: at an empty site and for a never-run source chat says "insufficient data" like the dashboard says "no data"; a typed estate/gaps tool ONLY if the owner says yes | scope enforced; same facts as the routes | 4.10 |
| 4.15 | analytics-verifier | Verify every estate count against Discovery fixtures and edge cases (empty tree, all missing, incomplete run, multi-building, 50,000-node cap, stale classification) | report; counts equal `/gaps` and `/tree` | 4.10 |
| 4.16 | qa-gatekeeper | Runner run (owner says when): estate routes on a real database, characterisation and OpenAPI tests; the owner decides recording of new goldens | exit 0 | 4.11, 4.14, 4.15 |
| 4.17 | customer-tester | Disposable-stack walkthrough (own `anzma-boxes-` project name, ports 18000-19999): no-seed install, synthetic data from the simulator, a manager opens the dashboard and the estate | report vs the promise; no demo row ever visible | 4.16 |
| 4.18 | qa-gatekeeper | Step A PASS/FAIL | verdict | 4.17 |

**Status 2026-12-22.** Step A is built and not committed. Run results (reported in chat, no report files): 4.11 security review done, no Critical/High, its Medium items fixed and not re-reviewed; 4.15 count check 487 of 493, stale multi-building finding fixed; 4.16 runner passed with demo data (compare mode) and a signed-in no-seed stack answered empty; goldens recorded with Amr's OK in chat on 2026-12-22 (O-A7). **4.18 independent verdict: FAIL.** Open: 4.17 was walked on demo data, not a no-seed install; the static dashboard has no email sign-in (owner decision); camera and door words are missing from the classification rules. Step B and 4.12 are not built.

**Notices the owner sends to Ahmed for step A (exact list; agents never send):** (1) `app/dashboard/static/dashboard.html`: handle `window: null` and null `data_start` as "No data yet" (before 4.5); (2) `app/api/frontend_api.py` and `app/api/operational_response_models.py`: `window` optional on three models (4.5); (3) `app/boxes/identity/impl/rbac.py` `_POLICIES`: two new estate rows, plus `PERMISSION_COVERAGE.md` and the route-policy test (4.10); (4) DB box: the schema/seed split, `dashboard_core.get_filter_options`, and the tests that read the seed (4.5, 4.6); (5) the React console `frontend/` (nullable `window`, regenerate `types.ts`); (6) for later, not touched now: the hard-coded system lists (`reference_data.SYSTEM_CODES`, `_SYSTEM_TO_UI` and `SYSTEM_TO_UI`, `dashboard.html` `SYSTEMS` and the select, `setup.html`, `ANALYTICS_SYSTEMS`, the `system_types` CHECK) and the chat demo dates (G-35, `chat/impl/answers.py:717-718`); (7) Ingestion is untouched.

## Slice 5: MQTT discovery and the database-schema driver
| # | Agent | Task | Done when | Depends on |
|---|---|---|---|---|
| 5.1 | iot-engineer | Semantics note: MQTT topic tree (listen window, retained, never complete), DB catalogue as raw nodes | rules marked spec or unverified | 4.12 |
| 5.2 | connector-engineer | Docs first: MQTT `discovery.raw_tree`; DB-schema driver manifest, limits, read-only account rules | docs only | 5.1 |
| 5.3 | connector-engineer | MQTT `discover_nodes`, bounded window, no publish | simulator tests; `complete=false`; no publish reachable | 5.2 |
| 5.4 | connector-engineer | `connectors/db_schema/` for the first engine, catalogue only | only allowlisted catalogue statements run; read-only session; no SELECT on user tables | 5.2 |
| 5.5 | qa-gatekeeper | Runner run with a disposable broker and database | exit 0; write attempt fails on the read-only role | 5.4 |
| 5.6 | security-reviewer | Review of slice 5 | no High/Critical open | 5.4 |
| 5.7 | qa-gatekeeper | Slice PASS/FAIL | verdict | 5.5, 5.6 |

## Cross-cutting
- Install flow: client IT gives a read-only account; installer writes secrets and the instance file; the runtime starts; Core finds a running instance with no discovery and calls `discover_now`; the runtime walks and returns the v1.2 snapshot to Discovery; Discovery stores it through the Ingestion method, classifies it, auto-approves with an audit line; the dashboard shows the tree, gaps and health. If a step fails, retry with backoff and show the failure on the source-health node; never a blank or demo dashboard.
- Re-run: automatic when the client changes a system or the dashboard (hook into the customising function; touches the dashboards area), plus on demand; the result is compared with the last run (new / changed / missing / returned; missing kept).
- Notices the owner sends to Ahmed (the agents never send messages): Ingestion public method (2b.8), RBAC rows (4.2), matching to buildings and external ids (3.9, 3.10), the approver rule if point-to-metric mapping were ever automated, anything touching freshness or alerts.
- Runner runs needed: 2b.12, 3.14, 4.7, 4.16, 5.5.
- Not in scope: saving free-form mapping edits, any control or write path, AI classification, database query history or data, the EBO live run, the React console build, vendor alarms.

## Open decisions (owner)
Step A (2026-12-21), answers needed before 4.5 / 4.10: O-A1 permission for the estate (`sources.view` as decided, or `dashboard.view`: Executive and Maintenance roles lack `sources.view`); O-A2 wording of the two "no data" marks; O-A3 who creates the first building on a client install; O-A4 who builds the manager's estate panel (static page or React console); O-A5 `multi_building` source shown whole to a one-building caller or not; O-A6 Dashboards 2.0.0 box-level empty payload vs MINOR with the payload in `frontend_api.py`, and the matrix edge `dashboards -> discovery`; O-A7 recording of new goldens. Already settled by the owner (2026-12-21): scope rule for the tree routes (building-wide, `sources.view`); Discovery only proposes, no Core rows in step A.

Earlier list: Node-kind vocabulary and confidence threshold; matching when a source spans several buildings (data_sources.building_id is NOT NULL today, Ahmed-owned); whether Discovery creates Core rows or only proposals; scope rule for tree routes; retention of runs and missing nodes; re-run schedule; who builds the tree view (static page now or console later); chat tool; MQTT listen window; which database engines first; EBO phase position (waits for the new plan); stray folder `%SystemDrive%/` (owner deletes).

## Risks
Core cannot reach the runtime today (loopback only, one control token): decisions 2 and 3 fix it; one building per source conflicts with multi-building sites; gap reasons and kinds are CHECK constraints, so each new vocabulary needs a migration; a full tree per run can grow (50,000 nodes per run); nothing is verified against a real client system (slices 2b to 5 prove behaviour on simulators and fixtures).
