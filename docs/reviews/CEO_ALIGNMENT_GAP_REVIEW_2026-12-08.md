# CEO alignment gap review — 2026-12-08

**Question:** does the existing code do what the CEO needs for phase 1 (= v0.2)?
**Code checked:**
- `E:\Anzma Working\Anzma Platform Production`, branch `console/slice1`, commit `80c4577` (WIP layer plus H1–H6 fixes).
- Read-only. Nothing was edited, committed or run in Docker.

**Measured against:**
- `docs/product_reference/Anzma_AI_Insight_v0_2_Engineering_Architecture.md` ("Arch", primary).
- The two Self-Service Blueprints ("BP").
- `docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md` ("scope note", items C1–C5 and goals 1–4).

**Method:**
- Six read-only agents each checked one area: spec-guardian, connector-engineer, analytics-verifier, chat-orchestrator, security-reviewer, software-engineer.
- The main session then re-checked the key claims directly (marked ✔ below).
- The agents ran unit tests without a database. pytest is not installed, so a few test files were not run.
- No integration test was run. Integration results quoted from `WIP_LAYER_REVIEW_2026-12-07.md` are marked *reported*.

**Status words:**
- **BUILT-VERIFIED**: a named test passed in this check.
- **BUILT-UNVERIFIED**: code exists, but nothing proves it works.
- **PARTIAL**, **WRONG**, **MISSING**.

---

## 1. Summary

The data and analytics core is good. The surfaces the customer actually sees are mostly missing or not to spec. Nothing for customer customisation exists yet, except the back-end for custom roles.

**Solid (keep and build on):**
- The reference REST connector is a separate process. It is authenticated and paginated, and it is honest about missing pages (21 unit tests in `test_reference_rest_g1` pass).
- The connector SDK has a contract and a manifest.
- `doors.after_hours` and `devices.offline_frequency` are deterministic and handle DST, duplicates and silence correctly.
  - 35 + 109 unit tests pass (2 skipped), so golden tests A01 and A02 pass at unit level.
- The result envelope is in place, with limitations, `status` and evidence refs (23 tests).
- The tool registry and the guarded tool runner are in place.
- Data-driven roles with building and system scope exist (back-end), and route permissions fail closed.
- The H1 and H6 fixes still hold.

**Missing or wrong for v0.2:**
- Reports.
- More than one dashboard per user, and the dashboard spec.
- The embedded chat host page.
- The React console.
- The attendance "cannot compute" reply.
- The maintenance analysis over HTTP and chat.
- Most of the chat path.

**Missing for the CEO clarifications:** C1 (customer KPIs), C4 (module on/off) and C5 (incident presentation and delivery channels) do not exist. C2/C3 exist in the back-end only.

---

## 2. Findings by area

### 2.1 Chat — goal 2 ("answer only in the operational field") is NOT met
| Finding | Status | Evidence |
|---|---|---|
| Only 2 question types use the typed tool path (doors, offline) | PARTIAL | `app/api/chat_lite.py:526-604` |
| All other questions use keyword matching into hard-coded SQL | WRONG vs Arch §10 | `chat_lite.py:969-1016`, `chat_facts.py:36-56` |
| `chat_facts` always reports grounding as passed (P1 still open). Applies to users with full scope only; scoped users skip `chat_facts` and get a 403 for unsupported questions (`chat_lite.py:943-951`) | WRONG, close to the §18 hard stop | ✔ `app/api/chat_facts.py:60` |
| Off-topic and opinion questions are not refused: "poem about fire" returns a fire-alarm report marked grounded, and "opinion on…" lists DB table names | WRONG vs goal 2 | *Reported* (agent probe with a fake DB, see §5). The fire case is confirmed by reading the code: `chat_facts.py:25,53-55,60` |
| "alerts" means different things in different answers (P2 still open) | WRONG | `chat_lite.py:797-810` vs `database_api.py:78-88` |
| The legacy `/ask` route still writes alerts **and creates or attaches incidents** when a question is asked, with only `chat.use` needed | WRONG (a read path that writes) | ✔ `app/main.py:508-509`; `pipeline.py:28-29`; `rbac.py:143` |
| No `/api/v1/chat/query`, no per-query audit with the §10 fields, no injection test (A09) | MISSING | — |
| Maintenance cannot be reached from chat (demo item 5) | MISSING | — |
| When the model is down, the answer does not say so | PARTIAL | — |

### 2.2 Analytics and KPIs
| Finding | Status | Evidence |
|---|---|---|
| doors / offline correct, incl. DST, duplicates, silence ≠ offline | BUILT-VERIFIED | 35 + 109 unit tests |
| maintenance.candidates exists, but is locked until the policy is approved and not exposed | BUILT-UNVERIFIED / not reachable | ✔ `app/api/analytics_api.py:14` allows only 2 tools |
| attendance.lateness has no "cannot compute" stub (A04 fails) | MISSING | ✔ grep finds no attendance code |
| Top-level `result_id` is random on every call; no stored snapshots (P3 partly open) | WRONG / MISSING | ✔ `app/services/analytics/canonical.py:132` |
| Dashboard and health KPIs have no envelope, evidence or limitations | MISSING | `use_case.py:41-57, 100-163` |
| "now" = newest stored record on legacy paths (P4); double count of critical alerts (P6) | STILL OPEN | `dashboard_core_pg.py:305-315`, `equipment_health_pg.py:~112` |
| P5 (silence = offline in the camera chat answer) | **Overstated by the agent.** Only cameras that sent a `camera_offline` event are counted. Lower priority. | ✔ `chat_lite.py:273-283` |
| **C1 customer-defined KPIs** | MISSING | No KPI definition model, store, versioning or input-availability check. Building blocks exist: ToolSpec, registry, envelope, event vocabulary. |

### 2.3 Connectors and ingestion
| Finding | Status | Evidence |
|---|---|---|
| Reference connector: separate process, no Core DB access, bounded retry, page completeness, checkpoints | BUILT-VERIFIED | `connectors/reference_rest/*`, unit tests |
| Only `history.events` is implemented. No point discovery, telemetry, current state or subscription | PARTIAL | ✔ `connectors/reference_rest/manifest.json:7` |
| The connector management API (discover/map/sync) is **not mounted** (D3 open), so the setup wizard's later steps are refused: 403 "no registered permission policy" for signed-in users (`rbac.py:215-216`); 404 only when auth is disabled | MISSING in the running app | ✔ `app/main.py:556-563` |
| As designed, that module runs the connector inside Core and writes Core tables | WRONG vs Arch §3 (black box) | `connector_management_api.py:101-125, 389-424` |
| Test-connection checks `principal.grants`, which the live sign-in does not provide, so it fails for every signed-in user | WRONG (fails closed) | ✔ `app/api/connector_setup_api.py:87` |
| Route shapes differ from Arch §6; the connector id is hard-coded; no registry | WRONG | — |
| Quality and source time zone are dropped on events; no poll-interval field | PARTIAL / MISSING | `connector.py:223-226` |
| No 429/500/timeout test (A08) | MISSING test | — |
| **EBO readiness:** an adapter could push to ingest 1.0 today. Point discovery, point mapping, a credential vault, a poll/subscribe runner outside Core, and a connector registry are missing. | — | — |

### 2.4 Security, roles and permissions
| Finding | Status | Evidence |
|---|---|---|
| Customer-created roles with permissions plus building/system scope (`/admin/roles`) | BUILT-UNVERIFIED, back-end only, no screen | `app/api/admin_api.py:248-375` |
| Permissions are picked from a fixed list of 17; the customer cannot define new ones | PARTIAL for C2/C3 | `db/migrations/017_users_roles_rbac.sql:222-240` |
| No data-category scope or personnel gate **in the live model** (017/`rbac.py`). Both exist only in the legacy `authorization.py:14,88-89`, which chat does not call (P7). A10 cannot pass (a failing mandatory test). No person data is exposed today (*reported*, WIP P7) | MISSING in the live model | `017_…sql:84-90` |
| **Three permission models** live side by side (D2) | WRONG | `rbac.py`, `authorization.py`, `tool_runner.AuthContext` |
| Role edit can widen access beyond the editor's own scope (M5) | OPEN. Medium in the WIP review (*reported*); this check reads it as possibly high, because changing only permissions skips the role's existing scopes. security-reviewer to confirm | `admin_api.py:310-327` |
| Login hardening: lockout of the admin, 429 reveals emails, no CSRF token, rate limit per IP in memory | OPEN (medium) | `auth_service.py:160-181` |
| No embedding protection (frame-ancestors), no SSO; `/docs` public; legacy token on by default | MISSING / weak defaults | `security.py`, `main.py:70` |
| No tenant boundary: one install per customer | By design | ✔ `017_…sql:8` |
| Live alert replay is refused for users with partial scope | PARTIAL | ✔ `app/domain/rbac.py:278-280` |

### 2.5 Reports, dashboards, alerts, UI, packaging
| Finding | Status | Evidence |
|---|---|---|
| Reports (HTML/PDF/CSV, ReportSpec, signed links) | MISSING | No code in `app/` |
| Dashboards: one layout per user, version fixed at 1, fixed widget names, no chat proposal. A06 fails. | WRONG vs Arch §12 | ✔ `db/migrations/020_dashboard_layouts.sql:17` |
| Alert stream with cursor backfill, Socket.IO push and client dedupe | PARTIAL: no event_id/transition events, no heartbeat vs last-data display, no browser test | `alert_stream_api.py`, `dashboard.html:1500-1752` |
| React console | MISSING; no Node stage in the Dockerfile | ✔ no `frontend/` or `console/` |
| Setup wizard | PARTIAL: Connect/Test only; KPI and first-dashboard steps missing | `setup.html` |
| **C4 module on/off** | MISSING. The permission names and `_POLICIES` are a natural choke point. | — |
| **C5 incident presentation** | MISSING. Thresholds hard-coded; the only channel is on-screen. SMTP exists for account emails only (`email_service.py`), so it could be reused for alert delivery | ✔ `app/domain/alerts/alert_config.py:9` |
| Alert reconnect without loss or double display (A07) | PARTIAL: client logic exists; unit replay tests only, no browser/restart test | `dashboard.html:1500-1752` |
| Positive/negative tests, fresh install, demo, independent QA (Arch §2 row 8); legacy regression (A11); clean install on a second environment (A12) | PARTIAL: fresh install proven after H5 (*reported*, WIP review); no tag, QA record, demo or second-environment run | — |
| **Goal 3, smooth friendly UX** | MISSING: no console, no sign-in screen in the static UI, no screens for roles, KPIs, modules or incident settings | `README.md:139` (token prompt) |
| Migration numbering collision (two `014_*`, D4) | OPEN | ✔ `db/migrations/` |

---

## 3. Black-box and scalability (goals 1 and 4)
- **Black-box today:**
  - the connector package and wire contract (ingest 1.0, manifest);
  - the tool registry and envelope;
  - the domain vs repository layering.
- **Not black-box:**
  - `app/main.py` (1,058 lines) holds auth middleware with inline SQL, incidents, ingestion, Socket.IO and a background loop;
  - `chat_lite.py` (1,055 lines) mixes routing and raw SQL;
  - the legacy UI is one 2,073-line HTML file;
  - there are duplicate dashboard, alert and chat paths;
  - the connector management module was designed to run inside Core;
  - `app/services/{reports,dashboards,alert_stream,query_gateway}` from Arch §4 do not exist.
- **Dead code to remove or decide on:** `legacy/`, `managed_auth_api`, `_agent_answer` in `chat_lite.py`. That last one has a prompt rule allowing "general explanations", which conflicts with goal 2.

## 4. Repo docs that over-claim or are stale
1. `docs/PHASE1_STATUS.md`:
   - Line 52 (current header) says G4 "DONE (core verification)". Line 150 is an earlier log entry ("UNRUN … DONE only after those steps pass") with no later entry recording that run. The header and the log disagree. The DONE claim has not been reproduced at `80c4577` (`test_multibuilding_g4` BLOCKED, *reported* in WIP review §6).
   - Its gate names also reuse the Architecture gate names with different meanings.
2. `deliverables/CEO_Team_Progress_Email_Draft.md:10`: "connected-chat checks passed 3/3". This has not been reproduced at `80c4577` (*reported* as BLOCKED in the WIP review).
3. `README.md:5` still describes a deployment bearer secret only (stale).
4. `CHANGELOG.md` covers v0.1 only. `docs/PRODUCT_REQUIREMENTS_TRACEABILITY.md:21` understates saved layouts.

## 5. Process note (honesty)
- The chat agent's probe script once reached real DB code that tried `127.0.0.1:5432`. Nothing was listening, so the connection failed and nothing was read or written. The agent then stubbed out all DB access.
- Port 5432 is off-limits by project rule. Future agent briefs must say "no DB connection at all in test scripts".
- pytest is not installed locally, so `test_maintenance_candidates`, `test_tool_runner` and `test_default_tools_and_coverage` were not run. `test_rbac` route-matrix tests need psycopg2.

## 5b. Audit
`work-auditor` checked 19 claims against the code on 2026-12-08. Verdict: **ACCEPT WITH CORRECTIONS**.
- Its corrections have been applied: line numbers, the `/ask` incidents, the 403 vs 404, the live-model wording, the M5 severity, the PHASE1_STATUS wording, the test counts, and the added rows for A07, row 8/A11/A12 and goal 3.
- Still to confirm: the M5 severity, and whether test-connection returns 500 or 403. Both go to security-reviewer.

## 6. Decisions needed from Amr / the CEO (before planning)
1. Are Blueprint onboarding, discovery, mapping and KPI selection (BP §3/§8) in phase 1? Which gate set is official: Arch G0–G4 or BP G0–G5?
2. Written CEO confirmation of C1–C5 and "smart cities"; one installation per customer (current design) or several?
3. C5 delivery channels for phase 1. Arch §2 excludes email distribution.
4. Real BMS: strictly after v0.2? The scope note lists it as a phase-1 goal in §3 and as after v0.2 in §5.
5. C2/C3: is picking from a fixed permission list enough, or must customers define new permissions? Is a data-category scope needed (Arch §14 says yes)?
6. D1/D2: which identity and permission model wins? This blocks console Slice 1 (sign-in, "My access").
7. Who approves the maintenance scoring policy? Until then A03 stays locked.
8. Remove the `chat_facts` demo path and the writing `/ask` route before any demo?

## 7. Rough priority if the decisions go as expected (recommendation, not a plan)
1. **Chat integrity**: one typed path, an off-topic refusal, no forced "grounded", no writing `/ask`. This is goal 2 and the hard stop.
2. **One identity and permission model**, with data category and personnel gate; fix M5. This unblocks custom roles and the console.
3. **Result snapshots and a stable `result_id`**, so reports and dashboards can reuse results. This underpins reports, dashboards and KPIs.
4. **Customer KPI builder design** (C1), then **module toggles** (C4) and **incident configuration** (C5).
5. **Reports, multi-dashboards, then the console and embed.**
6. **Connector management out of Core, plus a registry.** This prepares the EBO connector after v0.2.
