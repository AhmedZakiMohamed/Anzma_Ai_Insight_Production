# Black-box structure audit — 2026-12-08

**Question (Amr):** the code should be built from black boxes (DB, Model, Connector, Analytics, …) that talk only through API blocks (e.g. "A-DB"). Then a box can be replaced, for example a new database, without editing code everywhere. How far along is this, and what are the gaps?

**Code checked:** `E:\Anzma Working\Anzma Platform Production`, branch `console/slice1`, commit `80c4577`.
- Read-only, static only: nothing run, no database, no model calls.

**Measured against:**
- Amr's description.
- `docs/MODULAR_ARCHITECTURE.md` and `docs/REPOSITORY_RESTRUCTURE_PLAN.md` (21 Nov, "Proposed").
- CEO architecture §3–§5 and §15.
- `docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md`.

**Method:**
- Three read-only agents covered the DB box, the Model box, and the whole box map (an AST import scan plus reading).
- The main session re-checked key claims (marked ✔).

---

## 1. Summary
**The folders exist, the seeds of the API blocks exist, but the boundaries are not enforced.**

**Seeds that are already there:**
- `A_DB` exists by name. ✔ `app/services/database_api.py:1` reads "In-process A_DB call point".
- A model interface exists (`ModelProvider`, ✔ `app/domain/ai/model_provider.py:19`).
- An analytics entry point exists (`AnalyticsUseCase`, shared by HTTP and chat).
- The connector SDK contract exists.
- There are no import cycles.
- The connector package never imports Core.

**But:**
- **SQL runs in about 26 `app/` files outside the DB area** (7 route files, about 11 domain files, `main.py`, 7 services), plus 8 `scripts/`.
- There are **5 different ways to open a database connection**.
- **Two database driver versions** are used side by side.

So today, **replacing PostgreSQL would mean touching most of `app/`**. The Model box is about half built. The Connector box is clean on the connector side, but not on the Core side.

| Box | State | Can it be replaced today? |
|---|---|---|
| DB | Seed only (`A_DB` = read functions in `database_api.py`, 2 Protocols) | **No.** About 26 `app/` files (+ 8 scripts) hold SQL; 5 connection paths |
| Model | Interface exists, partly vendor-specific | Another Ollama model: config only. A hosted API: new adapter plus about 5 edits outside the box (*assumed* estimate) |
| Connector | Connector package is clean (HTTP only) | Core side **no**: the live `/setup` test-connection route (`connector_setup_api.py:102`, wired at `main.py:557`) runs the connector inside Core, and the unwired management code also runs syncs there |
| Analytics | `AnalyticsUseCase` + tool registry + envelope | Partly. Dashboard KPIs, chat facts and alert rules compute outside it |
| Identity & Access | Spread over domain, `security.py`, 3 route files and `main.py` | No (also D1/D2: three permission models) |
| Alerts & Incidents, Chat, Dashboards | Logic split across `main.py`, route files and domain | No |

---

## 2. DB box (target: only the DB box imports a driver or holds SQL)
| Finding | Evidence |
|---|---|
| SQL in route files (7): `admin_api`, `connector_management_api`, `managed_auth_api`, `auth_api`, `chat_lite`, `dashboard_builder_api`, `frontend_api`. (`chat_facts` reads through `database_api`) | grep counts; audit recount |
| Transactions are committed by routes after domain code wrote through a cursor it was handed. No unit-of-work boundary | `main.py:473` |
| Tests are coupled to SQL: about 46 test files use fake cursors or `execute(`. Moving SQL means rewriting them. About 28 integration tests exist and can serve as the characterisation baseline | `tests/unit`, `tests/integration` |
| SQL in `main.py` (auth scope queries, `audit_log` insert, `/ask`, `/events` insert) | `main.py:128-254, 398, 511, 887` |
| Domain logic takes database cursors and runs SQL (about 11 files: alert/incident engines, evidence, auth_service, rbac, account_tokens, the 3 tools) | ✔ `incident_engine.py:19` imports `db_adapter`; `assign_incidents(cur)` at `:72` |
| Five connection paths: `db_adapter.connect()`; `main.day2_connect` (raw psycopg2, bypasses the adapter); `chat_lite` opens its own; 2 repositories open their own; injected callables return raw connections | ✔ `main.py:295`; ✔ `chat_lite.py:705` |
| Two drivers in use (psycopg 3 and psycopg2), imported directly even in domain and route code | ✔ `requirements.txt:3,6`; `alert_engine.py:13`; `frontend_api.py:18` |
| The adapter's own comment says it is "the ONLY place" that touches the DB. Not true today | ✔ `db_adapter.py:2` |
| Database connection settings (the PG* variables) are read in 7 places | `main.py:96,298,913`, `security.py:99`, `chat_lite.py:710`, `dashboard_core_pg.py:214`, `tool_readonly_pg.py:29` |
| PostgreSQL-only SQL in about 20 files (ON CONFLICT, jsonb, date_trunc, statement_timeout, row locks) | *assumed* count (73 hits, not each reviewed) |
| Migrations: two `014_*` files; two schema paths (compose mounts 003–012, then a migration runner); two schema copies | ✔ `db/migrations/` |

**Proposed A-DB:** plain-data interfaces (Python Protocols), no cursors, no driver types.
- **ConnectionProvider / UnitOfWork** owns the connection and error mapping.
- Repositories:
  - Ingest
  - Asset/Identity
  - Alert/Incident (+ evidence)
  - Freshness
  - AnalyticsReadModels
  - User/Session/Token/AuditLog
  - DashboardLayout
  - ConnectorConfig
  - ResultSnapshot (new, needed for reports)
  - KpiDefinition (new, needed for C1)
- **Migrations** are owned by the box, one folder per database engine.

## 3. Model box (target: swap Qwen/Ollama for another local model or a hosted API by adding one adapter)
| Finding | Evidence |
|---|---|
| The interface exists, and callers never see Ollama URLs or payloads | ✔ `model_provider.py:19-25` |
| Ollama-only settings are part of the interface (`keep_alive`) and set by callers (`num_ctx`, `num_predict`) | ✔ `model_provider.py:24`; `chat_lite.py:151,584` |
| `main.py` builds `OllamaProvider` directly; no provider switch; settings named `OLLAMA_*` | ✔ `main.py:33,57` |
| The vendor name is written into the database schema (`explanation_source IN ('ollama','fallback')`) | ✔ `anzma_schema_and_seed.sql:99`, `db_adapter.py:207` |
| The chat tool-selection prompt and tool schemas live in the route file, not in the box | `chat_lite.py:66-86` |
| "Model unavailable", timeout, bad reply and refusal all look the same; no latency or model tracking | `explanation.py:73-76`, `chat_lite.py:102-105` |
| Dead code: `_agent_answer` / `AGENT_TOOLS` (prompt allows "general explanations"); the `ai_explainer` facade | `chat_lite.py:130-195` |
| Alert-explain can block about 240 s while holding a database connection (2 tries × 120 s timeout) | *inferred* from `main.py:466-473`, `explanation.py:69` |

**Proposed A-Model** (named in the agent's sketch as a `ModelBox` Protocol):
- **Methods:**
  - `select_tool(question, tools)` returns a validated tool choice or **Refused**. This enforces goal 2: questions outside the operational field are refused.
  - `explain(evidence, allowed_ids)`
  - `health()`
- **Typed outcomes** (Ok / Unavailable / Timeout / Malformed / Refused), with tracking of which model ran, how long it took, and whether the fallback was used.
- A provider factory (`MODEL_PROVIDER=`) and versioned prompt files.

## 4. Connector box
- **Clean side:** `connectors/` imports nothing from `app/`. It pushes to Core over HTTP ingest 1.0.
- **Not clean:**
  - `connector_management_api.py` (unwired) imports the connector package and runs syncs inside Core, with a polling loop. It also decrypts credentials and writes Core tables.
  - ✔ `connector_setup_api.py:14` imports the connector package, and the **live** `/setup` test-connection route runs `ReferenceRESTConnector(...).test_connection` inside Core (`connector_setup_api.py:102`, wired at `main.py:557`).
  - Both break CEO §5 ("connector runner is a separate process/container").
  - Tension for Amr to settle: CEO §15 lists `app/connectors/{registry.py,runner.py}` *inside* `app/`.
- **The connectors' own stores:** the reference connector's checkpoint (`connectors/reference_rest/checkpoint.py`, SQLite) and the simulator outbox (`simulator/outbox.py`) hold their own SQL. These are the connector's private state and belong to the Connector box, not the DB box (*recommendation*).
- **Target:**
  - A **Source Registry** inside an Ingestion box: sources, credentials, mappings, sync requests and status.
  - A **separate runner process** in `connectors/` that reads the registry over HTTP and pushes via ingest 1.0.
  - The **EBO connector** becomes a second package behind `connectors/sdk/contracts.py`.

## 5. Wiring and dependency direction
- **No import cycles.** `legacy/` is imported by nothing (dead).
- **Wrong-direction imports:**
  - domain → DB adapter (alert_engine, evidence, ✔ incident_engine), and domain → database driver directly (`alert_engine.py:13`)
  - domain → repositories (`default_tools.py:76`)
  - route → another route's private helpers (✔ `alert_stream_api.py:7` and `main.py:1018` use `frontend_api._alert`; also `_approved_origin`)
  - **The UI is served from inside Core** (dashboard and `/setup` pages, `main.py:284-291`), so the UI box is tied to the Core process
  - routes → adapters/repositories directly (`alert_stream_api`, `chat_lite`, `freshness_api`, `frontend_api`)
  - Core → connector package (§4)
- **`app/main.py` (1,058 lines) is not just wiring.** It also contains:
  - the auth middleware with scope SQL;
  - the database connection factory;
  - ingestion HTTP routes (`568-750`);
  - alert/event creation;
  - incidents and `/ask`;
  - Socket.IO;
  - a background detection loop.
- **Dependency passing is loose:** routers receive raw functions and modules (`day2_connect`, `pipeline`, `inc`). There are module-level globals, and `load_dotenv()` runs mid-file.
- **Unwired code:** `connector_management_api`, `managed_auth_api`, `services/managed_identity.py`.

## 6. Proposed box list (recommendation; needs Amr's confirmation)
| Box | Responsibility | API block | May call |
|---|---|---|---|
| Config | Settings, env, module on/off flags (C4) | `Settings` | — |
| DB | Connections, transactions, repositories, migrations | **A-DB** | Config |
| Model | Provider adapters, prompts, model health | **A-Model** | Config |
| Identity & Access | Users, sessions, roles, customer-made permissions (R2-5), scope, audit | **A-Identity** | DB, Config |
| Ingestion | Ingest 1.0, validation, identity mapping, **Source Registry** | **A-Ingest** (HTTP for connectors) | DB, Identity |
| Connector (separate process) | Read vendor (reference, **EBO**), normalise, push | HTTP ingest 1.0 + registry API | Core only over HTTP |
| Analytics / KPI | Tools, **KPI definitions (C1)**, envelope, **result snapshots** | **A-Analytics** | DB, Identity |
| Alerts & Incidents | Rules, thresholds (C5 config), lifecycle, live push | **A-Alerts** | DB, Analytics, Identity |
| Chat | Question → tool → grounded answer; out-of-scope refusal | **A-Chat** | Analytics, Model, Identity |
| Dashboards & Reports | Layouts, widgets, reports from snapshots | **A-Dashboard** | Analytics, DB, Identity |
| UI / Console | React console, setup wizard | Public HTTP API | Everything via HTTP |
| App shell | Builds the boxes and mounts routes (`main.py`, wiring only) | — | Everything |

Compared with `MODULAR_ARCHITECTURE.md` §3:
- **New:** Identity & Access, Config, KPI-as-data, module flags.
- **Changed:** Model is split from Chat orchestration; Evidence is folded into Analytics plus the Chat guards.
- **Departs from the CEO decomposition (needs Amr's decision):** CEO §3/§4 name a separate **Evidence + Result Cache** box and a **query_gateway** (authorization, bounds, approved tools, tracing). This proposal puts the result cache inside Analytics and the gateway duties inside Identity + Chat.

**API-block style (recommendation):**
- **In-process interfaces** (Python Protocols plus one container object built in `main.py`) for every box except Connector.
- The **Connector stays a separate process over HTTP**, as the CEO requires.
- Reason: 2 engineers and one deployment. Network calls between boxes would add cost with no benefit now. A box can still be replaced by writing a new class behind the same Protocol.

## 7. Safe order of work (recommendation; each step small, behaviour kept, tests first)
| # | Step | Size | Unblocks |
|---|---|---|---|
| 0 | **Guard tests:** an import-direction test (only the DB box may import a driver or hold SQL; Core may not import `connectors`), allowing today's offenders as a baseline list that can only shrink. Characterisation tests for the `main.py` routes against a **disposable** DB | S | Everything |
| 1 | **One connection provider:** `day2_connect`, `security.default_connection`, `chat_lite`, and the 2 repositories all go through `db_adapter`; database settings read in one place | S–M | DB box |
| 2 | **Settings + Container:** one config object; routers receive typed box objects instead of loose functions; move `load_dotenv` | M | All boxes |
| 3 | **Model box:** provider factory, neutral settings, typed outcomes + tracking, prompts out of `chat_lite` into `select_tool` with **Refused** | M | Chat goal 2 |
| 4 | **Split `main.py`:** ingestion, alerts/events, incidents, Socket.IO and the background loop into their boxes; auth middleware into Identity | M | Identity, Alerts |
| 5 | **Identity box** with the approved model (R3-3): one model, customer-made permissions, data category | M | Roles/permissions, console sign-in (Ahmed) |
| 6 | **A-DB step by step:** move SQL out of routes, then out of domain (the identity Protocol is the pattern), then `database_api` dashboard logic into Analytics | L (many small slices) | DB replaceability |
| 7 | **Analytics:** a formal A-Analytics, a result-snapshot store, then `KpiDefinition` + a generic KPI tool; chat reads only through A-Analytics | L | Chat integrity, reports, C1 |
| 8 | **Connector split:** a Source Registry in Ingestion, the runner as a separate process, Core no longer imports `connectors`; then EBO | L | EBO (phase 1) |
| 9 | **Housekeeping:**<br>• remove `legacy/` and the dead `_agent_answer` (with OK)<br>• the unwired `managed_auth_api` / `managed_identity` follow decision R3-3 (one identity model)<br>• fix the duplicate `014`<br>• one migration path<br>• make the stored model name vendor-neutral (schema change, with OK) | S–M | — |

Steps 0–2 are the foundation: without them, every later move risks breaking behaviour. Each step goes through the agent → auditor → owner-OK loop.

## 8. Docs that need updating
- `docs/REPOSITORY_RESTRUCTURE_PLAN.md` §2 is **stale**. It describes `App.py`, `day2_ahmed/`, `sys.path` edits and old file locations, and says no ingestion API exists (ingest 1.0 now exists). The steps and the compatibility rules (§4, §6) are still valid.
- `docs/MODULAR_ARCHITECTURE.md`: the principles still hold. The §5 "no ingestion API" claim is outdated. It lacks Identity, Config, KPI-as-data, module flags and the A-block idea.
- **Recommendation:** once Amr confirms the box list, write one new `docs/BLACK_BOX_ARCHITECTURE.md` (the box table, A-block contracts and the import rules) and mark the two Nov-21 docs as superseded.

## 8b. Audit
`work-auditor` re-checked 19 claims against the code on 2026-12-08. Verdict: **ACCEPT WITH CORRECTIONS**. The corrections are applied:
- the SQL file count (35 → 26 in `app/`, plus 8 scripts; `chat_facts` removed);
- the live connector route running inside Core;
- the CEO §5 vs §15 citation;
- line numbers, PG* settings read in 7 places, driver imports in domain/route code;
- the missed private-helper import and the UI served from Core;
- test coupling, transaction boundaries and the connectors' own stores;
- the departure from the CEO's Evidence/query_gateway boxes.

Step 6's size should include rewriting the SQL-coupled tests. Step 0 should reuse the existing integration suite.

## 9. Not verified
- No tests were run for this audit and no runtime behaviour was checked.
- `connectors/` stores and the `scripts/` SQL were only grep-scanned.
- The `db/` and `deploy/` folders were checked only partly.
- The PostgreSQL-only SQL count is approximate.
- Ahmed's newer commit `e5eb86e` on GitHub `main` ("Implement RBAC, authentication, dashboard, and user access") is **not** in this branch and was not audited. It may change the Identity and Dashboard findings.
