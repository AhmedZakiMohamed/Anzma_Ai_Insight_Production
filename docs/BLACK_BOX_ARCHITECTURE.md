# Black-box architecture (Core)

**Status:** APPROVED by Amr 2026-12-08 (decisions in §12a; O12 written CEO confirmation still open) — step 2 of `docs/plans/work-orders/2026-12-08-black-box-structure.md` · 2026-12-08 · branch `boxes/structure` @ `073d282`
**Supersedes:** `docs/MODULAR_ARCHITECTURE.md` and `docs/REPOSITORY_RESTRUCTURE_PLAN.md` (both marked, not rewritten).
**Sources:** CEO Architecture v0.2 §3/§4/§5/§15 (`docs/product_reference/Anzma_AI_Insight_v0_2_Engineering_Architecture.md`) · decisions R3-3/5/7/9–16 (`docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md` §5c) · `docs/reviews/BLACK_BOX_STRUCTURE_AUDIT_2026-12-08.md` · the code at the commit above (file:line cited; line numbers move as steps land).

**What this is.** The design every later step follows. We are **not swapping any box** (R3-9); we develop the existing code into boxes with the same behaviour (exceptions, each a planned behaviour change: R3-5 removals in step 6; the auth-off hardening in step 7 (§2.1); R3-3 removals in step 12; the M1 dashboard isolation fix in step 17 (§2.9); the new `503 RUNNER_UNAVAILABLE` and runner listener in step 19 (§9); the admin box-health route in step 9 (O7); and, only if the owner later decides it, removal of the chat SQL fallbacks (O2)). Each box gets one API box (an in-process Python `Protocol` plus a `CONTRACT_VERSION`); every other layer calls only API boxes (R3-10).

**Labels used.** *Existing* = read in code (file:line). *Extracted* = logic exists today inside a route or `main.py`; the step moves it into a method without changing behaviour. *Proposed* = this document's choice. *Open* = not decided by any document (see §12).

---

## 1. Box table

| # | Box | API box | Purpose | Owner note |
|---|---|---|---|---|
| 1 | Config | `Settings` | One typed Settings object; all `PG*/OLLAMA*/ANZMA_*` env reads in one place; module flags later (C4) | Amr (step 7). Module flags (C4): location and enforcement point **open** (§12a) |
| 2 | DB | **A-DB** | Connections, transactions, error mapping, repositories/read models, migrations; both drivers stay behind it (R3-14) | Amr |
| 3 | Model | **A-Model** | Provider-neutral model calls (Ollama today), provider factory, model health | Amr (`ai-engineer`) |
| 4 | Identity & Access | **A-Identity** | Users, sessions, tokens, roles, scope enforcement, audit; keeps `users`+`user_sessions`+`rbac.py` (R3-3). R3-3 extension = **reserved slot** (Ahmed) | **Ahmed owns auth** (R3-7): Amr's steps only move/wrap; coordinate before steps 11, 12 |
| 5 | Ingestion (+ Source Registry) | **A-Ingest** | Ingest 1.0 wire contract, source credentials, asset identity mapping, Source Registry (R3-12) | Amr; **asset/person mapping code = Ahmed** (CEO §4, owner decision 2026-12-08) |
| 6 | Analytics / KPI | **A-Analytics** | Typed deterministic tools, result envelope, evidence + result cache (R3-11); query bounds + time zone (§10). KPI definitions/builder = **empty slot** (C1) | Ahmed leads analytics (CEO §4) |
| 7 | Alerts & Incidents | **A-Alerts** | Rules, incidents, freshness/liveness, explanations, live push + replay. Incident presentation = **empty slot** (C5) | **Alert channels / C5 = Ahmed** (R3-7): not in scope |
| 8 | Chat | **A-Chat** | Question -> approved tool -> grounded answer; tool routing (R3-11); per-query audit record + tracing (CEO §10; see §10 below) | Amr + Ahmed |
| 9 | Dashboards & Reports | **A-Dashboard** | Dashboard KPI views, layouts, widgets. Reports = **empty slot** | **Front-end customisation = Ahmed** (R3-7) |
| 10 | Connector runner | HTTP only (ingest 1.0 + registry/test endpoints) | Separate process under `connectors/`; reads vendors, pushes via HTTP (R3-12, CEO §5) | Amr |
| 11 | UI / Console | Public REST/JSON (+ Socket.IO for live alerts) | Static pages today; React console later (paused) | Front end = Ahmed |
| 12 | App shell | — | Builds Config + Container, mounts routers/static, hosts lifecycle; wiring only | Amr |

Not boxes (R3-11): Evidence / Result Cache (inside Analytics), query gateway (scope enforcement in Identity, tool routing in Chat).

**Naming trap.** CEO §4 calls `app/domain/identity` the source/building/asset mapping (Ahmed). That is *not* the user-login box. Here it is **asset identity mapping**, inside Ingestion; "Identity" means Identity & Access.

---

## 2. Protocol v1 signatures

Rules for this section: every method wraps a function that already exists (cited); nothing new is invented except items marked NEW, EXTRACTED, TRANSITIONAL or convention (`load_settings`, `health()`/`BoxHealth`, the typed errors of §7, `DbUnavailable`). Cursor/connection arguments disappear from the signature because the box owns the connection (the cited function takes a `cur`). Names are *proposed*; behaviour must equal the cited code. All `CONTRACT_VERSION = "1.0.0"`. Every box also exposes `health() -> BoxHealth` (§7) — a convention, not a wrapped function.

### 2.1 Config — `Settings`
Today: env is read in `security.py` (23 hits), `main.py` (18), `ai_explainer.py` (9), `tool_readonly_pg.py` (6), `dashboard_core_pg.py` (5), `auth_api.py` (5) and more (grep count of `ANZMA_`/`OLLAMA`/`PG*`); `load_dotenv()` runs mid-file at `main.py:30`.
```python
def load_settings(environ: Mapping[str, str] | None = None) -> Settings          # NEW entry point; merges the existing from_env readers below
class Settings:   # frozen; sections = the existing readers
    db: DbSettings            # PG* — main.py:96,298,913; security.py:99; chat_lite.py:710; dashboard_core_pg.py:214; tool_readonly_pg.py:29
    model: ModelSettings      # OllamaProvider.from_env  ollama_provider.py:18  (OLLAMA_HOST/MODEL/TIMEOUT)
    auth: AuthSettings        # auth_service.py:81 ; legacy token/cookie flags security.py:39-60 ; ANZMA_AUTH_DISABLED main.py:74
    mail: MailSettings        # email_service.py:51
    rate_limit: RateLimitSettings   # rate_limit.py:26
    cors: list[str]           # security.py:180 (cors_origins_from_env)
    freshness: SourceLivenessConfig # config/source_liveness.py (from_env; used freshness.py:547); freshness_defaults.py, config/freshness_api.py
    loops: DETECT_INTERVAL, ALERT_POLL_INTERVAL   # main.py:1005-1006
    chat: CHAT_USE_LLM        # main.py:564
    connectors: ANZMA_CONNECTOR_ALLOWED_ORIGINS / _ALLOW_HTTP_ORIGINS   # connector_setup_api.py:51-57; step 19: + runner_url, runner_secret (repr hidden), runner_timeout_seconds (ANZMA_RUNNER_URL / _SECRET / _TIMEOUT_SECONDS)
```
**Shipped in step 7 (2026-12-09/10), `CONTRACT_VERSION` 1.0.0.** Files: `app/boxes/config/api.py` (Protocol `ConfigAPI`, `config_box()`, re-exports), `errors.py` (`ConfigError`, `InvalidSetting`, `MailConfigurationError`, `InsecureConfiguration`), `impl/settings.py` (all readers, `Settings`, `load_settings`, `validate_security`, `auth_off_warning`), `impl/dotenv_filter.py`, `impl/box.py` (`ConfigBox`, `BoxHealth`, `Check`), `impl/freshness_defaults.py`, `impl/reference_data.py` (`app/config/` is gone; `SYSTEM_CODES` and the freshness defaults are importable from `api`). Logger `anzma.config` (the two freshness warnings keep `anzma.freshness`). Tests: `tests/unit/test_config_settings.py` (defaults equal the old code, `.env` filter, warning, import-time check), `tests/contract/config/` (real + `tests/fakes/config.py`). The import guard ENV category is 0. **Step 9 (2026-12-10), `CONTRACT_VERSION` 2.0.0:** `BoxHealth`/`Check` moved to the shell (`app/shell/health.py`); `ConfigAPI.health()` now returns plain data (a dict with `box`, `status`, `contract_version`, `checks`), so no box imports the shell (MAJOR bump by §6; no consumer existed). `ConfigAPI` gained the call-time section readers `db()`, `model()`, `auth()`, `connectors()`, `login_rate_limit()`, `account_link_rate_limit(log)`, `cors_origins(log)`, `coverage_attestations_file()` (each takes `environ`, None = process environment) and the `load_*` section-loader re-exports were removed from `api.py` (`load_settings`, `load_process_dotenv`, `load_dotenv_file` stay). New `MissingSecret(ConfigError)` (code `CONFIG_MISSING_SECRET`); `DbSettings.environment` (from `ANZMA_ENVIRONMENT`) was added for G-42.
Deliberate differences from the sketch above: (1) mail is **not** a field of `Settings`; `MailSettings.from_env` validates on demand because the app starts without SMTP. (2) Non-shell modules read their section at call time through the box (`config_box().db()`, `.auth()`, `.connectors()` ...) instead of receiving it: it reads the process environment exactly as the replaced `os.getenv` calls did (tests and the characterisation runner change `PGDATABASE` per run). They move to constructor arguments with their own box steps; the routers and handlers in `main.py` already get the Container's objects. (3) Settings classes that existed elsewhere moved here and are re-exported from their old modules (`RateLimitSettings`, `MailSettings`, `auth_service.AuthSettings` = `LoginSettings`, `SourceLivenessConfig`).
**Still open: C4 module flags** (empty slot, no field, location and enforcement point undecided, §12a).
**Behaviour change (owner 2026-12-09, done in step 7):** `.env` may no longer set `ANZMA_AUTH_DISABLED` (process env only); a loud warning is logged whenever auth is off; `validate_security_configuration()` runs at import, not only at startup (`main.py:18` .env filter, `:55` validation, `:64` warning). Module flags (C4): **empty slot**. `app/boxes/config/impl/reference_data.py` (`SYSTEM_CODES`, also via `api`) is static reference data, importable by any box.

### 2.2 DB — `A-DB`
Transitional by design: step 8 adds the connection provider; step 20 moves the remaining SQL. The cursor surface is a **separate Protocol, deleted in step 20**, so its removal is not a break of the stable contract (see §6).
```python
class ConnectionProvider(Protocol):                       # TRANSITIONAL (A_DB_Session), not under CONTRACT_VERSION
    def connection(self, *, connect_timeout: int = 5) -> ContextManager[Connection]       # db_adapter.connect :37 ; main.day2_connect :295
    def readonly_cursor(self, statement_timeout_ms: int = 15_000) -> ContextManager[Cursor]  # tool_readonly_pg.readonly_cursor :21
    def dashboard_connection(self) -> Connection          # ADDED in step 8: dashboard_core_pg.open_readonly :206 returns a psycopg v3 connection (UTC session, 'change-me' password fallback), not a cursor
    # chat_lite.py:705 no longer opens its own connection: it receives main.day2_connect (checked in step 8)

class ADB(Protocol):                                      # STABLE read/write API, plain data only
    def check_ready(self) -> bool                         # database_api.py:450
    def get_building_id(self, building_code: str) -> int | None                  # :35
    def get_building_codes(self, building_ids) -> list[str]                      # :45
    def get_dashboard_filter_options(self) -> tuple[dict, list[dict]]            # :57
    def get_dashboard_summary(self, *, system_type=None, building_id=None, start_time=None, end_time=None) -> dict  # :68
    def get_dashboard_overview(self, hours, system_code, building_code, *, allowed_systems=None) -> dict  # :272
    def get_dashboard_trends(self, hours, system_code, building_code, *, allowed_systems=None) -> dict     # :357
    def get_equipment_health_data(self, *, hours, system_codes, building_code, fault_recovery_pairs, not_counted_events, fault_events)  # :739
    def get_alert_page / get_alert_detail / get_alerts_after / get_latest_alert_cursor / get_alert_scope_map   # :522 / :505 / :474 / :464 / :488
    def get_source_liveness_page / get_freshness_page / get_data_gap_page                                   # :556 / :606 / :678
    def get_chat_*(...)                                   # :78-240 (chat read models; vanish with R3-5/step 16 if unused)
    class DatabaseUnavailable(RuntimeError)               # db_adapter.py:33 -> typed error DbUnavailable (§7)
```
**Step 9 changes (2026-12-10), `CONTRACT_VERSION` 2.0.0:** `DbAPI.health()` returns plain data like Config (shell-owned `BoxHealth`). **G-42:** `dashboard_connection()` no longer falls back to the hard-coded password `'change-me'`: an unset `PGPASSWORD` raises `MissingSecret` (a `ConfigError`, message names the setting only) before any connect unless `ANZMA_ENVIRONMENT=local`, where it logs a warning on `anzma.db` and connects without a password. The text below describes step 8 as shipped.
**Shipped in step 8 (2026-12-10), slice 1 = connections only, `CONTRACT_VERSION` 1.0.0.** Files: `app/boxes/db/api.py` (Protocols `DbAPI` = `health()` only, stable; `ConnectionProvider` = the three methods above, TRANSITIONAL; `db_box(settings: DbSettings)`, `OPERATIONAL_ERRORS`, `json_param`, re-exported `DbUnavailable`), `errors.py` (`DbError`, `DbUnavailable`: code `DB_UNAVAILABLE`, retryable, also a `RuntimeError`), `impl/provider.py` (`PgDatabase`: the only module importing `psycopg`/`psycopg2`; logger `anzma.db`). The DB settings are a constructor argument; until the Container exists (step 9) callers pass `load_db_settings()` read at call time. Thin wrappers stay because many callers use them: `db_adapter.connect(connect_timeout=5, **overrides)` (overrides replace single `DbSettings` fields, as the scripts pass them), `db_adapter.guard`/`OPERATIONAL_ERRORS`/`Json`, `db_adapter.DatabaseUnavailable` (= `DbUnavailable`), `main.day2_connect` (`connect_timeout=0` = no limit, as before), `dashboard_core_pg.open_readonly`, `tool_readonly_pg.readonly_cursor`. No driver text is kept in `DbUnavailable`, `AuthBackendUnavailable` (`security.py`) or log lines (type name only). Tests: `tests/contract/db/` (real implementation with fake drivers, and `tests/fakes/db.py`), `tests/contract/conftest.py` blocks real connects. Import guard: `DRIVER` now also applies to the old DB-box files (allowlist 4 -> 1: only `alert_engine` legacy `Json`/`execute_values`). Not done in slice 1: `alert_engine` driver import, `scripts/state_parity_report.py` and `scripts/task5_parity_compare.py` (own `psycopg.connect`), driver text inside `services/freshness.py` failure messages (:492,:536,:551).

**Step 20, slice 1 (Alerts box), `CONTRACT_VERSION` 2.1.0 (MINOR: functions added).** Module-level cursor functions in `app/boxes/db/api.py`, TRANSITIONAL like `get_alert` (not in the `DbAPI` Protocol, so the signature snapshot is unchanged). They run on the caller's cursor, never commit, return plain data, and use the same SQL and parameters as before; the commit points stay in the Alerts code. Today they forward to `db_adapter` (lazy import: it imports this module). `Json(cur, obj)` (= `json_param`); `guard(fn)`; `enum_to_db(v)`; `load_context(cur, end, history_days=7)`; `latest_ts(cur)`; `store_alerts(cur, alerts) -> list[alert_id]` (ON CONFLICT DO NOTHING); `get_asset(cur, asset_id) -> dict | None`; `get_alert(cur, alert_id) -> dict | None`; `save_explanation(cur, alert_id, response) -> bool`; `asset_status_rows(conn, start, end)` (forwards to `dashboard_core_pg`, which stays for scripts, integration tests and Dashboards); `store_alerts_legacy(cur, alerts, start, end) -> int` (the old `alert_engine.store_alerts`, moved unchanged into `impl/provider.py`, the only place importing `psycopg2.extras`; no caller today). The Alerts impl files (`alert_engine`, `incident_engine`, `pipeline`, `asset_state`) import only `app.boxes.db.api` now. Allowlist 15 -> 9. Tests: `tests/contract/db/test_db_contract.py`. The SQL text of `incident_engine` and `asset_state` still sits in those files on the caller's cursor (a later slice may move it); this slice removed the imports.

**Step 20, slice 2 (shell and scripts), `CONTRACT_VERSION` 2.2.0 (MINOR: function added).** `connect(connect_timeout=5, **overrides)` in `app/boxes/db/api.py` forwards to `db_adapter.connect` (looked up per call, so tests may patch either `main.da.connect` or `db_adapter.connect`). `main.py`, `security.py` and the six scripts that used `db_adapter` (`apply_migrations`, `create_first_admin`, `freshness_admin`, `freshness_job`, `ingestion_admin`, `manage_users`) now import `app.boxes.db.api as da` (`da.connect`, `da.OPERATIONAL_ERRORS`, `da.DbUnavailable`); same errors, same fail-closed PGPASSWORD checks. Allowlist 9 -> 7 (DB-INTERNAL 2 -> 0). Left with an in-file comment as owner-approved script entry candidates: `scripts/state_parity_report.py`, `scripts/task5_parity_compare.py` (own psycopg v3 `connect` with autocommit and `conn.execute`) and the inline Python in `scripts/test/in_container.sh` (`CREATE DATABASE ... TEMPLATE`). Still open (G-44): `database_api` calls `db_adapter.connect` at about 15 sites.

**Step 20, slice 3 (the SQL moves into the box), `CONTRACT_VERSION` 2.3.0 (MINOR: names added, none removed).** The code of `app/adapters/database/db_adapter.py`, `app/services/database_api.py`, `app/repositories/dashboard_core_pg.py`, `equipment_health_pg.py` and `alert_queries_pg.py` now lives in `app/boxes/db/impl/` (`connection.py` = `connect` + `guard`, `alert_rows.py` = the engine-shaped cursor functions, `stored_reads.py` = dashboard KPI / stored-alert / freshness / equipment-health reads, `dashboard_core.py`, `equipment_health.py`); same SQL text, parameters, commit points and error classes. The old modules are deleted (no forwarders). `app/boxes/db/api.py` re-exports: `get_building_id`, `get_building_codes`, `get_dashboard_filter_options`, `get_dashboard_summary`, `get_dashboard_overview`, `get_dashboard_trends`, `check_ready`, `get_latest_alert_cursor`, `get_alerts_after`, `get_alert_scope_map`, `get_alert_detail`, `get_alert_page`, `get_source_liveness_page`, `get_freshness_page`, `get_data_gap_page`, `get_equipment_health_data`, `DashboardError`, `NoDataError`, `EquipmentHealthData`, and the cursor-style KPI core `open_readonly`, `asset_status_rows`, `format_ts`, `core_dashboard_summary` (= `dashboard_core.get_dashboard_summary`). `api.connect` calls `impl.connection.connect` per call, which is now the one patch point for every DB read in tests (`app.boxes.db.impl.connection.connect`). Importers (Alerts, Analytics, Dashboards, Chat edge, `main.py`, `connector_setup_api`, scripts, tests) import `app.boxes.db.api`. The Chat -> DB allowlist entry only changed path (`app.services.database_api` -> `app.boxes.db.api`); allowlist stays at 7. G-44 and G-81 closed; G-86 (raw DB row shapes returned to Alerts) is still open.

Cursor-taking functions that become repository methods in step 20 (signatures fixed then, **not in v1**): `db_adapter.load_context :100`, `latest_ts :157`, `store_alerts :162`, `get_asset :181`, `get_alert :192`, `save_explanation :205`, `incident_engine.*`, `evidence.*`, `auth_service.*`, `account_tokens.*`, `rbac.load_authorization :96`, `ingestion.*`, `IdentityPostgresStore` (`identity_pg.py:60`), `freshness.run_once :472`, `asset_state.run_once :157`, `dashboard_core_pg.*`, `equipment_health_pg.fetch :19`, plus the SQL in `admin_api`, `auth_api`, `connector_management_api`, `chat_lite`, `dashboard_builder_api`, `main.py` (audit §2: 26 `app/` files + 8 `scripts/`; *reported*, not recounted here).
Migrations: `db/migrations/*.sql` and `scripts/apply_migrations.py` move under the DB box in step 20. Two `014_*` files exist (housekeeping, step 21).

### 2.3 Model — `A-Model`
```python
class ModelProvider(Protocol):
    def complete(self, *, messages, tools=None, response_format=None, options=None, keep_alive=None) -> ModelReply   # model_provider.py:19-25
@dataclass ModelReply(content, tool_calls: tuple[ToolCall,...], prompt_tokens)                                         # :13 ; ToolCall :7
def provider_from_settings(settings: ModelSettings) -> ModelProvider     # wraps OllamaProvider.from_env ollama_provider.py:18 (main.py:57 builds it directly today)
```
Existing, kept as is: `OllamaProvider.complete` (`ollama_provider.py:25`). **Defined by step 10, not existing today:** `MODEL_PROVIDER` factory switch, typed outcomes (Ok/Unavailable/Timeout/Malformed), `Refused` type (not emitted), versioned prompt files. They are added as a MINOR bump if they only add; they are not part of v1.0.0.
Known leak to fix in step 10: `keep_alive` (Ollama-only) is in the signature (`model_provider.py:24`); callers set `num_ctx/num_predict` (`chat_lite.py:151,584`, audit §3, *reported*).
**Shipped in step 10 (2026-12-10), `CONTRACT_VERSION` 1.0.0** (first version that exists in code; the sketch above was never shipped, so its `keep_alive` parameter is not a break). Files: `app/boxes/model/api.py` (Protocol `ModelAPI` = `complete(*, messages, tools=None, response_format=None, options=None) -> ModelReply` + `health() -> dict`; DTOs `ModelReply`, `ToolCall`; factory `model_box(settings: ModelSettings)`; `load_prompt(name, version=1)`; re-exported errors), `errors.py` (`ModelError` with `code`/`message`/`retryable`; `ModelUnavailable` MODEL_UNAVAILABLE retryable, `ModelTimeout` MODEL_TIMEOUT retryable, `ModelMalformed` MODEL_MALFORMED; `ModelRefused` MODEL_REFUSED **defined, never raised** (test); `UnknownProvider`; `UnknownOption` MODEL_UNKNOWN_OPTION, added in 1.2.0 (G-78): the Ollama provider accepts only `temperature`, `num_ctx`, `num_predict`, `keep_alive` in `options` and refuses any other key before sending), `impl/ollama.py` (`OllamaProvider`, moved from `app/adapters/model_providers/ollama_provider.py`; logger `anzma.model`), `prompts/alert_explanation.v1.txt` and `prompts/chat_tool_router.v1.txt` (byte-identical to the inline strings they replaced, `tests/unit/test_model_prompts.py`; a new wording is a new `v2` file). Outcomes: a reply = Ok; transport failure -> `ModelUnavailable`, timeout (also a connect timeout wrapped in `URLError`) -> `ModelTimeout`, unreadable JSON/shape/tool arguments -> `ModelMalformed`; messages are fixed text (provider text can echo `OLLAMA_HOST` userinfo), the cause stays on `__cause__`. No HTTP edge maps model errors today (chat and `/alerts/{id}/explain` both catch every exception and fall back deterministically), so nothing was added to an HTTP error map. **`MODEL_PROVIDER`** (Config `ModelSettings.provider`, default `ollama`, Config contract 2.1.0; name from `docs/DECISION_MATRIX.md:478`): the factory accepts only `ollama` (case/space-insensitive); anything else raises `UnknownProvider` at Container build, so the app does not start. `health()`: `GET <host>/api/version`, 2 s, never a generation, never raises, the message is a type name only (no host). **`keep_alive`:** removed from the signature; `chat_lite` passes it inside `options` and the Ollama provider lifts it to the request top level, so the request body is byte-identical (`tests/contract/model`, old-vs-new comparison run before the old file was deleted); `num_ctx`/`num_predict`/`keep_alive` values still sit in `chat_lite` as opaque provider options (G-56). **Step 16 (G-56 closed), `CONTRACT_VERSION` 1.1.0:** the values moved unchanged into the Model box as the named profile `model_options("chat_tool_router")` (`api.py`, MINOR: function added); Chat passes `options=model_options(...)`, so the request body to Ollama is byte-identical (`tests/contract/model` compares the profile against the old inline dict; `tests/contract/chat` compares the whole request from the chat path with the real provider and a stubbed transport). G-60: the explanation "reminder" and retry texts are now `prompts/alert_explanation_reminder.v1.txt` / `alert_explanation_retry.v1.txt` (byte-identical, `tests/unit/test_model_prompts.py`). Moved out: `ai_explainer.py` is Alerts code (it calls `explanation.explain`), now `app/domain/ai/ai_explainer.py` building its provider through `model_box()`; `app/domain/ai/model_provider.py` is gone (its types are in `api.py`); `validation.py` dropped its annotation-only `ModelProvider` import (Analytics may not import Model). Tests: `tests/contract/model/` (real implementation with a stubbed `urlopen`, and `tests/fakes/model.py`; `tests/contract/conftest.py` now also blocks `urlopen` for contract tests), `tests/unit/test_model_prompts.py`. Import guard: allowlist 40 -> 36 (EDGE ai_explainer x3, validation -> model x1).

### 2.4 Identity & Access — `A-Identity`
Existing pieces are spread over `security.py`, `auth_service.py`, `rbac.py`, `account_tokens.py`, `passwords.py`, `email_service.py`, `rate_limit.py`, `auth_api.py`, `admin_api.py`, `main.py:61-274,907-972`. Ahmed's core (auth_service, account_tokens, passwords, email_service, migrations 017–020) is identical on both lines (step 0), so v1 **wraps, does not redesign**.
```python
# authentication
def resolve_principal(self, token: str | None) -> Principal | None            # security.py:171 -> SessionAuthenticator.resolve :124 -> auth_service.resolve_session :219
def login(self, *, email, password, source_ip=None, user_agent=None) -> LoginOutcome   # auth_service.py:143 ; HTTP handler auth_api.py:484
def logout(self, token: str | None, *, source_ip=None) -> bool                # auth_service.revoke_session :239 ; auth_api.revoke_cookie_session :554
def revoke_user_sessions(self, user_id: int) -> int                           # auth_service.py:252
def token_from_authorization(self, value: str | None) -> str | None           # security.py:229
def validate_security_configuration(self) -> None                            # security.py:66 (startup check)
# authorization / scope (the "gateway" scope enforcement, R3-11)
def load_authorization(self, user_id: int) -> Authorization                   # rbac.py:96
def route_permission(self, method: str, path: str)                            # rbac.py:196
def authorize_request(self, principal, *, method, path, query, body) -> AccessDecision   # EXTRACTED (move only) from the middleware main.py:61-274:
        # rbac.permission_denial :211, requested_building :240, requested_system :230, scope_filter_error :262,
        # chat_scope_error :303, resource_identifier :322 + the scope SQL main.py:128-252 + audit insert main.py:254-262
def restrict_filter_options(self, result, authz, asset_pairs) -> dict         # rbac.py:80
def target_within_actor(self, target_user_id, authz) -> bool                  # rbac.py:176
def alert_delivery_decision(self, principal, building_id, system_code) -> str # EXTRACTED main.py:933 (+ _load_socket_user_authorization :907)
def authenticate_socket(self, auth, cookie_header) -> Principal | None        # security.py:252,267 ; main.py:976 connect handler
# account lifecycle
def issue_account_token(self, *, user_id, purpose, created_by, expires_at=None)       # account_tokens.py:59
def accept_account_token(self, *, raw_token, password, purpose, source_ip=None, ...)  # account_tokens.py:79
def validate_password / hash_password / verify_password                       # passwords.py:37 / :57 / :81
def send_invitation / send_password_reset                                     # email_service.py:155 / :165
def login_rate_limit(key) -> int | None                                       # rate_limit.py:64 (InMemoryTokenBucket.retry_after)
# user / role / permission administration — EXTRACTED from handlers; signatures fixed in step 11
#   admin_api.py:204-894 (permissions, roles, scope-options, user access, users CRUD, audit list), auth_api.py:325-484 (invitations, resets)
```
Errors present today: `AuthBackendUnavailable` (`security.py:28`), `AccountTokenError` (`account_tokens.py:28`), `PasswordPolicyError` (`passwords.py:33`), `EmailConfigurationError/EmailDeliveryError` (`email_service.py:26,30`).
**R3-3 extension — reserved slot, Ahmed, not in v1:** customer-made permissions (R2-5), data-category scope, personnel gate, M5 fix (CEO §14: role + building + system + data-category checks). `authorize_request` will need to carry these decisions; a new method or parameter is a MINOR bump (§6).
**R3-3 removals in step 12, not part of v1:** `authorization.py` (`is_authorized :78`, `permitted_systems :102`), `managed_identity.py`, `managed_auth_api.py`, 016 `app_users` tables, the `tool_runner` building check. Still using them today: `use_case.py` (`principal.grants`, lines 123–249) and `connector_setup_api.py:87`.

**Shipped in step 11 (2026-12-11), `CONTRACT_VERSION` 1.0.0** (move/wrap only, no redesign, no M5; Ahmed's freeze confirmed by the owner). Files: `app/boxes/identity/api.py` (Protocol `IdentityAPI`: `resolve_principal`, `token_from_authorization`, `service_route_allowed`, `validate_security`, `require_service_token`, `authorize_request`, `alert_delivery_decision`, `authenticate_socket`, `load_socket_authorization`, `building_codes`, `restrict_filter_options`, `health`; DTO `AccessDecision(denied, hidden, authorization, rbac_systems)`; factory `identity_box(auth_disabled, db)`), `errors.py` (`IdentityError`; `AuthBackendUnavailable` AUTH_UNAVAILABLE retryable, moved here from `security.py`; `AuthorizationUnavailable` AUTHZ_UNAVAILABLE retryable, fixed message), `impl/` (Ahmed's `rbac`, `auth_service`, `account_tokens`, `passwords`, `email_service`, `rate_limit`, `authorization`, `managed_identity` moved with their bodies unchanged, only import lines differ; `security.py` = the authentication half of the old `app/security.py`; `box.py` = `IdentityImpl`, logger `anzma.identity`). **Gateway scope enforcement (R3-11)** is `authorize_request`: the user branch of the old `main.py` middleware cut out verbatim (route permission, H3 per-permission scope narrowing, requested building/system, body selectors for `/alerts`, `/events`, `/api/v1/analytics/execute`, `/chat`, record checks for alert/incident/asset ids, the `audit_log` insert and commit); the body is read through a `read_json` callable so the box needs no HTTP types. `app/api/auth_middleware.py` keeps the HTTP part (401 AUTH_MISSING/AUTH_INVALID, 503 AUTH_UNAVAILABLE, 403 SERVICE_AUTH_NOT_ALLOWED, then 403 AUTH_FORBIDDEN / 404 RESOURCE_NOT_FOUND / 503 AUTHZ_UNAVAILABLE from the decision); texts and status codes are unchanged. Wired: `Container.identity` (built before the Model box; `Container.health()` includes it; `overrides["identity"]`), `main.py` registers `create_middleware(container.identity)` and the Socket.IO `connect` calls `authenticate_socket`; the `_SocketSink` asks `alert_delivery_decision`. Callers moved off the DB box / rbac: Chat gets `identity` (constructor, keyword) and asks `building_codes` (the Chat -> DB allowlist entry is gone, G-96/G-146); Dashboards gets `identity` and asks `restrict_filter_options` (G-113 for the rbac import; its own `get_building_id`/`get_building_codes` reads stay on the DB box, an allowed edge). Factories of other boxes: `chat_box(..., identity=...)` and `dashboards_box(db, analytics, identity)` take a new argument (their CONTRACT_VERSION is not bumped: the factory is not part of the Protocol; callers are the Container and tests). **Transitional surface outside the version (G-70 style):** `api.py` re-exports Ahmed's modules and helpers (`auth_service`, `account_tokens`, `rbac`, `authorization`, `managed_identity`, `Authorization`, `Scope`, `Principal`, `default_connection`, `db_error_types`, `cookie_secure`, mail and rate-limit types, `hash_password`, `ROLE_DEFINITIONS`, `is_authorized`, `permitted_systems` ...) because the identity routers (`auth_api`, `admin_api`, `managed_auth_api`) still run their SQL in the handlers and are module-level routers, not Container-injected (G-149); `use_case.py` (Analytics), `connector_management_api` and the other routers import `rbac`/`Authorization`/`is_authorized` from `api.py`. **Not done (not mechanical, logged):** extracting login/logout/tokens/admin handlers into box methods (the "signatures fixed in step 11" lines above); Container-injecting the identity routers; G-133 (a handler-level 403 stays audited as granted) and G-10 (503 text 'Database unavailable'). Tests: `tests/contract/identity/` (21 tests; the real implementation over a scripted connection plus the HTTP edge over `tests/fakes/identity.py`). Import guard: allowlist 7 -> 5 (EDGE chat -> db and ROUTER-PRIVATE main -> auth_api._cookie_secure gone: `/auth/session` and `/auth/logout` moved into `auth_api.py`).

### 2.5 Ingestion + Source Registry — `A-Ingest`
**Shipped in step 13 (2026-12-10): see the paragraph after the sketch; the sketch below is the design that preceded it.**
HTTP wire contract (ingest 1.0) is unchanged: `POST /api/v1/ingest/batches` (`main.py:652`), `GET /api/v1/ingest/batches/{id}` (`:709`).
```python
def authenticate_source(self, authorization: str | None) -> SourceCredential   # ingestion.authenticate :64 (parse_key_prefix :59)
def ingest_batch(self, source, body: dict, received_at: datetime) -> tuple[dict, bool]   # ingestion.process_batch :352 ; transaction/commit points main.py:675-701 (preserve)
def get_batch(self, source, batch_id: str) -> dict                             # EXTRACTED main.py:709-747
def schema_ready(self) -> bool                                                 # main.py:619 (_ingestion_schema_ready)
def admit(self, key_prefix: str) -> int | None                                 # rate_limit.ingestion_rate_limiter.retry_after (rate_limit.py:64), used main.py:682
def create_event(self, body) -> dict                                           # EXTRACTED legacy POST /events main.py:862 (EventCreate :838)
# asset identity mapping (domain/identity/__init__.py)
def map_asset / map_door(self, *, source_code, external_id, asset_code) -> MappingResult   # :130 / :133
def resolve_asset / resolve_door(self, *, source_code, external_id)                         # :138 / :142
def map_many(self, requests, *, dry_run=True) -> MapManyResult                              # :146
```
Errors: `IngestionError` (`ingestion.py:30`, own wire envelope `.response()`), `RecordRejected` (`:47`), identity errors `IdentityNotFound/IdentityConflict/InvalidExternalId` (`identity/__init__.py:12-20`).
**Shipped in step 13 (2026-12-10), `CONTRACT_VERSION` 1.0.0.** Moved, not redesigned; the ingest 1.0 request and response bodies, headers and status codes are unchanged (`tests/contract/ingestion` compares them with the step-4 goldens `POST_api_v1_ingest_batches.json` and `GET_api_v1_ingest_batches_batch_id.json`, read only). Files: `app/boxes/ingestion/api.py` (Protocol `IngestAPI`, DTO `BatchOutcome(result, replay)`, `AdmissionLimiter`, factory `ingestion_box(db: ConnectionProvider, limiter)`, `asset_identity(cursor)`, `parse_key_prefix`, re-exported errors and identity DTOs), `errors.py`, `impl/box.py` (`IngestionImpl`, logger `anzma.ingestion`), `impl/batches.py` (was `app/services/ingestion.py`), `impl/identity.py` (was `app/domain/identity/__init__.py`), `impl/identity_pg.py` (was `app/repositories/identity_pg.py`); the three old files are deleted. **Differences from the sketch above:** (1) `authenticate_source`, `schema_ready`, `admit` and `ingest_batch` are one method, `ingest_batch(authorization, body, *, batch_id) -> BatchOutcome`, because the old handler ran them on ONE connection with commit points after the credential check and at the end (`main.py:675-701`, preserved, tested); admission (`admit`) is the injected `AdmissionLimiter`, still the module instance `rate_limit.ingestion_rate_limiter` (Identity's file, step 11), so a 429 is an `IngestionError` with `retry_after` that the edge turns into the `Retry-After` header. (2) `get_batch(authorization, batch_id)` takes the raw header and authenticates inside. (3) `create_event(*, asset_id, event_type, ts, severity, details)` is the legacy `POST /events` SQL; its typed errors `EventInvalid` (422), `EventConflict` (409), `EventUnavailable` (503) keep the old `{"detail": message}` bodies; `EventCreate` and the route stay in `main.py` (they share validators with `POST /alerts`, step 15). (4) The asset identity mapping methods (`map_asset`, `map_door`, `resolve_*`, `map_many`) are not box methods: they are `IdentityMappings` over a caller-owned cursor, from `asset_identity(cursor)` (only `scripts/ingestion_admin.py` and tests use them; the doc's claim that `identity_pg` opens its own connection was wrong, it takes the caller's cursor). (5) DB outages: the box catches the DB box's `OPERATIONAL_ERRORS`/`DbUnavailable` itself and raises `IngestionError(503, SERVICE_UNAVAILABLE)` (same body as before). (6) `health()`: connects (2 s) and checks that `data_sources` and `v_unmapped_external_assets` exist (the old `_ingestion_schema_ready`), status ok/down, message = a type name or a fixed text. Edge: `app/api/ingestion_api.py` (routes, request models `IngestionBatch`..., and the app-wide `RequestValidationError` handler that `main.py` registers) takes `container.ingest`. The 5 MiB body checks stay at the edge (HTTP concern). Import guard: allowlist 36 -> 35 (DB-INTERNAL `ingestion.py` -> `db_adapter`; `json_param` now comes from `app.boxes.db.api`). The `connector_setup_api` / `connector_management_api` routers stay in `app/api/` untouched (their `CORE-CONNECTORS` and `ROUTER-PRIVATE` entries remain: step 19 / O3).
**Source Registry: existing data only** — `data_sources` + ingestion credentials from migrations 006–008, read through `authenticate_source`; managed by `scripts/ingestion_admin.py` (outside `app/`). Nothing else is wired. The unwired `connector_management_api.py` + migration 022 (secrets, sync runs, discovered assets) are **not** in v1 (Open question O3).

### 2.6 Analytics / KPI — `A-Analytics`
Absorbs evidence + result cache (R3-11) and the query bounds + time-zone handling of the dissolved query gateway (§10). **KPI definitions / builder (C1): empty slot** (a definition store and a generic run method will be added as a MINOR bump; never free SQL). Result cache: **empty slot** (no cache exists; `result_id` exists in the envelope but is not stable, P3 is out of scope).
```python
def execute(self, analysis: str, start_date: date, end_date: date, *, building_code=None,
            after_local: time = time(20, 0), systems=None, authorization=None) -> dict   # use_case.py:165  (drops principal/cursor params: principal= is the R3-3 grants path)
def equipment_health(self, hours: int, *, system_code=None, building_code=None, authorization=None) -> dict   # use_case.py:101
def run_tool(self, name: str, args, auth_context) -> Envelope                  # tool_runner.py:161
def tool_names(self) -> list[str] ; def agent_tools(self) -> list[dict]        # registry.py:40 ; :43
def alert_evidence(self, alert_id, authorized_building_codes=None)             # evidence.py:101
def incident_evidence(self, incident_id, authorized_building_codes=None)       # evidence.py:75
def validate_envelope_evidence(self, result, *, authorized_building_codes=None, ...)   # envelope_evidence.py:358
def guard_tool_answer(...) ; def run_guarded_tool(registry, tool_name, arguments, *, ...) # tool_answer_guard.py:78 ; :198
```
Errors: `AnalyticsAuthorizationError(code)` (`use_case.py:18`), `AnalyticsBuildingNotFound` (`:24`), `AnalyticsDataUnavailable` (`:28`), `ToolRegistryError` (`registry.py:10`).
The two dashboard methods that were on `AnalyticsUseCase` (`dashboard_overview`, `dashboard_trends`, `_dashboard_scope`) moved to **Dashboards** in step 17 (O1, G-70); `DashboardQueries` is gone from the Analytics api.

**Shipped in step 14 (2026-12-10), `CONTRACT_VERSION` 1.0.0.** Moved, not redesigned: tools, envelopes (byte-identical except `result_id`, which was never stable), the answer guard and the evidence check behave as before; no KPI builder, no result cache (both stay empty slots, P3/P4/P6 untouched). Files: `app/boxes/analytics/api.py` (Protocol `AnalyticsAPI`, factory `analytics_box(db: ConnectionProvider)`, re-exports of the errors, `AuthContext`, `Envelope`, the response contract `standard_response` / `freshness_limitation` / `GROUNDING_SUPPORTED`..., and the module-level `alert_evidence` / `incident_evidence`), `errors.py` (`AnalyticsAuthorizationError`, `AnalyticsBuildingNotFound`, `AnalyticsDataUnavailable`, `ToolRegistryError`: old bases kept, `code` and `retryable` added), `impl/box.py` (`AnalyticsImpl`, logger `anzma.analytics`; extends the old `AnalyticsUseCase`), `impl/use_case.py`, `canonical.py`, `operational.py`, `tool_runner.py`, `readonly.py` (was `app/repositories/tool_readonly_pg.py`), `impl/tools/*` (was `app/domain/tools`), `impl/evidence/{evidence,envelope_evidence,numeric_integrity,tool_answer_guard,validation}.py`, `impl/operations/*`; the old files are deleted. **Differences from the sketch above:** (1) `alert_evidence` / `incident_evidence` / `validate_envelope_evidence` take the caller's cursor first (`cur`): their callers (`main.py`, `pipeline.explain_alert`) already hold one inside their transaction. (2) `execute` / `equipment_health` keep `principal=` (R3-3 grants path, goes in step 12) and `execute` keeps `cursor=` (a caller-owned cursor, only chat passes it, step 16). (3) `run_guarded_tool` has no `registry` parameter: the box owns its registry (`DEFAULT_REGISTRY`, the three default tools registered on first use as before). (4) `validation.py` was split (O4): the response contract stays in Analytics, the alert-explanation flow (`explain_alert`, `validate_explanation`, `assess_*`) moved unchanged to `app/domain/ai/alert_validation.py` (Alerts), which imports the contract from `app.boxes.analytics.api`. (5) `health()` connects (2 s) and checks that `buildings`, `assets`, `event_records`, `telemetry_records` exist. (6) Transitional, outside `CONTRACT_VERSION`: `DashboardQueries` (`dashboard_overview`/`dashboard_trends`, O1, step 17), `execute_operational_analysis` (Chat's no-box fallback, step 16) and the module-level evidence functions (Alerts pipeline, step 15). **Step 16:** `execute_operational_analysis` is no longer re-exported (Chat always calls `execute`, without `cursor=`; the `cursor` parameter stays on the Protocol, unused by `app/`, G-70). New transitional Protocols `ChatReads` / `ChatReadSession` (not under `CONTRACT_VERSION`, O2): `AnalyticsImpl.chat_reads()` opens one operational connection + cursor, exactly as the chat route did, and serves Chat's fixed read-only fallback queries from `impl/chat_reads.py` (SQL and the `_run_readonly_sql` wrapper moved verbatim from `chat_lite`). The stored-alert read for the playbook answer goes through `app.boxes.db.api.get_alert` (a lazy transitional wrapper of `db_adapter.get_alert`, not in the DB Protocol, step 20). Edge: `analytics_api.create_router(analytics, db_errors=())` takes `container.analytics` (the `db` parameter and the `AnalyticsUseCase(connect)` default are gone, G-50); `frontend_api` and `chat_lite` still name the parameter `analytics_use_case` but now receive the box. `equipment_health.py` stays at `app/domain/analytics/` because the DB box still imports its constants (two EDGE entries until step 20). The `maintenance_candidates` -> `alert_config.T` import (EDGE, O4) is still allowlisted: the thresholds are part of the score fingerprint at import time. Import guard: allowlist 35 -> 28 (DB-INTERNAL 16 -> 12, EDGE 10 -> 7); `EVENT_MAP` moved to `app/boxes/db/impl/event_map.py` and is re-exported by `app.boxes.db.api` (not part of its Protocol) so the evidence check no longer imports `db_adapter`.

### 2.7 Alerts & Incidents — `A-Alerts`
**Shipped in step 15 (2026-12-10), `CONTRACT_VERSION` 1.0.0** (`app/boxes/alerts/api.py`, `errors.py`, `impl/`). Moved, not redesigned: every method is a former handler or function with the same SQL, commit points and results.
```python
# detection and explanations (each opens its own connection and commits where the old handler did)
def detect(self, hours: int | None = None) -> dict                              # pipeline.detect ; HTTP POST /alerts/run
def explain_alert(self, alert_id, *, use_llm=True, persist=True) -> dict        # AlertNotFound(LookupError) ; HTTP POST /alerts/{id}/explain
def explain_incident(self, incident_id, *, use_llm=True) -> dict                # pipeline.explain_incident (no route today)
# incidents
def list_incidents(self, *, status=None, severity=None, building_code=None, system_type=None) -> list[dict]   # UnknownBuilding(ValueError) ; GET /incidents
def get_incident(self, incident_id) -> dict                                     # IncidentNotFound(LookupError) ; GET /incidents/{id}
def incident_evidence(self, incident_id) -> dict                                # through A-Analytics ; GET /incidents/{id}/evidence
def set_incident_status(self, incident_id, status) -> dict                      # engine LookupError -> 404, ValueError -> 409 ; POST /incidents/{id}/status
# manual alert
def create_alert(self, *, rule_id, asset_id, severity, summary, title, first_ts, last_ts, facts) -> dict   # UnknownRule / UnknownAsset (422), DuplicateAlert (409) ; POST /alerts
# stored-alert reads (raw rows; alert_view shapes them) and freshness views (raw rows; None = unknown building)
def alert_page / alert_detail / alerts_after(after_id, limit=None) / latest_alert_cursor / alert_scope_map
def freshness_page / source_liveness_page / data_gap_page
# jobs on a caller-owned connection (scripts/freshness_job.py)
def run_freshness(self, conn, now, batch_size=250) / run_asset_state(self, conn, evaluated_at)
# live feed
async def deliver(self, alerts, scopes, sink: LiveSink) -> int | None           # what is sent to whom
def start_feed(self, sink) / stop_feed(self)                                    # detect every DETECT_INTERVAL s, poll, deliver
def health(self) -> dict                                                        # plain data; checks the tables alerts and incidents
```
- **Packaging.** Engines and pipeline (`alert_config`, `alert_engine`, `incident_engine`, `pipeline`), explanation and grounding (`explanation`, `recommendations`, `grounding`, `alert_validation`, `ai_explainer` facade), freshness and asset state (`freshness`, `asset_state`, `asset_state_rules`) and the alert row shape (`alert_view`) are in `app/boxes/alerts/impl/`; the box object is `impl/box.py`. HTTP edge (not part of any box, doc 3): `app/api/alerts_api.py` (incident routes, `/alerts/run`, `/alerts/{id}/explain`, `POST /alerts`, `POST /events` with `AlertCreate` / `EventCreate`; same paths, validators, status codes and bodies), `frontend_api.py` (the `/alerts*` routes), `alert_stream_api.py`, `freshness_api.py`: each takes the box API from the Container (`create_router(alerts, ...)`), no raw `database_api` callables any more.
- **Typed errors** keep their builtin bases so the edge maps them exactly as before: `AlertNotFound`, `IncidentNotFound` (LookupError, 404), `UnknownBuilding` (ValueError, 400), `UnknownRule`, `UnknownAsset` (ValueError, 422), `DuplicateAlert` (ValueError, 409); a lost database stays `DbUnavailable` (503, no driver text). `message` is the old `detail` text.
- **Live delivery.** The Socket.IO server object, the connection registry and the ASGI composition stay in the shell (`main.py`); the shell passes the box a `LiveSink` (`sockets`, `decide`, `send`, `revoke`). The box decides what is sent to whom: `deliver` asks `sink.decide(principal, building_id, system_code)` per alert and per socket (Identity decision: allow / scope / revoke / unavailable; today still `main._socket_alert_decision`, it moves with step 11) and sends only on "allow". `start_feed` runs the loop (detect, poll, scope map, deliver) as one background task; the shell starts and stops it in its lifecycle hooks.
- **Analytics edge.** The pipeline receives the Analytics box (`analytics=`) for `alert_evidence` / `incident_evidence`; without one (scripts, integration tests) it falls back to the module-level functions of the Analytics api (transitional, G-70).
- **Transitional, outside `CONTRACT_VERSION`:** `alert_config` and `recommendations` re-exported from `api.py` (Chat reads thresholds and the playbook until step 16), `alert_view` / `SYSTEM_TO_UI`, `run_freshness` / `run_asset_state`. The engines still import `db_adapter` (4 allowlisted DB-INTERNAL files plus the DRIVER entry for `alert_engine`) until step 20.

**Incident presentation (C5, Ahmed): empty slot.** Not built here.

### 2.8 Chat — `A-Chat`
**Shipped in step 16 (2026-12-10), `CONTRACT_VERSION` 1.0.0** (`app/boxes/chat/api.py`, `errors.py`, `impl/`). Moved, not redesigned: every answer, routing rule, fallback and refusal is the old code (`impl/answers.py` is `app/api/chat_lite.py` minus its SQL and HTTP parts).
```python
class ChatIn(BaseModel)                                                         # the POST /chat body, unchanged (moved from the router)
def suggested_questions(self, authorization=None) -> dict                      # was the questions route
def answer(self, body: ChatIn, *, authorization=None, scoped_systems=None) -> dict   # was the chat route; ChatInvalid / ChatScopeRequired / ChatUnavailable
def health(self) -> dict                                                       # plain data, no I/O: tool router loaded
def chat_box(model: ModelAPI | None, analytics: ChatAnalytics, *, use_llm_default: bool, db_errors=()) -> ChatAPI
```
- **Dependencies (matrix):** Model (`complete` with `load_prompt("chat_tool_router", 1)` and `model_options("chat_tool_router")`), Analytics (`execute` for the two typed tools, no `cursor=`; transitional `chat_reads()` for the O2 fallbacks), Config (`ALERT_THRESHOLDS`, the same dict as `alert_config.T`). **No SQL and no DB-box import in chat** (`tests/contract/chat` scans the box). `db_errors` is passed by the Container (`OPERATIONAL_ERRORS` + `DbUnavailable`, what `main.DB_ERRORS` was) because Chat may not import the DB box.
- **Kept known violations (allowlisted, doc 4):** the playbook answer imports `app.boxes.alerts.api` (`recommendations.recommend`, `alert_config.plain_fact`): Chat -> Alerts is not in the matrix and stays a known violation while the O2 fallbacks stay; (the authorized-building lookup is the Identity box's `building_codes` since step 11, so the Chat -> DB edge is gone).
- **Typed errors** (`code`, `message` = the old `detail` text): `ChatInvalid` (blank message, 400), `ChatScopeRequired` (`AUTH_SCOPE_REQUIRED`, 403 with `{code, message}`), `ChatUnavailable` (`CHAT_DATA_UNAVAILABLE`, retryable, 503 "Database unavailable"; only the exception type is logged). The edge `app/api/chat_lite.py` maps them; route function names, paths, bodies and status codes are unchanged.
- **Model failures (G-79):** a typed `ModelError` and any other exception from `complete()` both give the same deterministic fallback with the "model was unavailable" note (as before); the log line carries the type name only. Logger `anzma.chat` (was `app.api.chat_lite`).
- **Tests:** `tests/contract/chat/` (real box over `tests/fakes/model.py` / `tests/fakes/analytics.py`, and `tests/fakes/chat.py`; wire test of the edge; Ollama request bytes); the chat unit tests changed only import paths, patch targets and router call sites (one assertion on the removed cursor argument, see the step-16 report).
**Out of scope for v1:** `/ask` and `chat_facts` (removed step 6, R3-5); `Refused` behaviour (not emitted). The deterministic fallbacks (alert counts, cameras, metrics, incident list, CRAC threshold, playbook) stay for now (O2, §12a); since step 16 their SQL is the Analytics box's transitional `chat_reads()`. **Per-query audit record** (CEO §10: intent, tool, normalized parameters, user/role, source IDs, duration, result_id, validation status) and tracing belong to Chat (§10); not built in v1.

### 2.9 Dashboards & Reports — `A-Dashboard`
Reports: **empty slot** (no report code exists).
```python
def filter_options(self, authorization) -> dict            # database_api.get_dashboard_filter_options :57 + rbac.restrict_filter_options :80 ; HTTP main.py:357
def summary(self, *, system_type=None, building_id=None, start_time=None, end_time=None) -> dict   # database_api.py:68 ; HTTP main.py:371 (dashboard_core_pg.get_dashboard_summary :797)
def overview(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict   # use_case.dashboard_overview :39 -> database_api.get_dashboard_overview :272 ; HTTP frontend_api.py:73
def trends(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict     # use_case.dashboard_trends :48 -> database_api.py:357 ; HTTP frontend_api.py:99
def equipment_health(...)                                  # delegates to A-Analytics.equipment_health ; HTTP frontend_api.py:124
def widgets / get_layout / put_layout / restore_default_layout / put_default_layout(role_id)   # EXTRACTED dashboard_builder_api.py:253,263,279,293,303 (WidgetSpec :15, DashboardLayout :25)
```
**Shipped in step 17 (2026-12-11), `CONTRACT_VERSION` 1.0.0, STRUCTURE ONLY** (owner decision: no behaviour change). Files: `app/boxes/dashboards/api.py` (Protocol `DashboardsAPI` = `filter_options`, `summary`, `overview`, `trends`, `equipment_health`, `health`; `SYSTEM_TO_UI` / `SYSTEM_FROM_UI` now owned here, G-88; factory `dashboards_box(db, analytics)`), `errors.py` (`DashboardsError` > `DashboardsInvalid` (a ValueError) > `DashboardsBuildingNotFound`, `DashboardsNoData`; `DashboardsAuthorizationError(code, message)`, `DashboardsUnavailable`: messages are the old `detail` texts, never driver text), `impl/box.py` (`DashboardsImpl`, logger `anzma.dashboards`: the scope rules moved unchanged from `AnalyticsUseCase._dashboard_scope`; the equipment-health shaping moved from the route; health checks 5 tables). Edges: `app/api/frontend_api.py` `create_router(alerts, dashboards)` maps the typed errors to the old statuses (NoData 503 on overview/trends/equipment-health, but 400 on `/dashboard/summary`, as before: the old `NoDataError` was a `DashboardError`); `main.py` `/dashboard/filters` and `/dashboard/summary` call `container.dashboards`. **The SQL did not move:** `database_api.get_dashboard_*` and `dashboard_core_pg` stay DB-box files (step 20), byte-identical; the box reaches them through `database_api` (G-109). **Reports** and the layout builder (`dashboard_builder_api.py`, own SQL) stay out of the box API (G-110). **M1, G-5, G-7, G-9 are NOT fixed here** (owner, 2026-12-11): they remain open, see the work-order Log.

### 2.10 Connector runner, UI/Console, App shell
| Box | Contract |
|---|---|
| Connector runner | No Python Protocol. Faces Core only by HTTP: ingest 1.0 and the registry/test endpoints (§9). Internal SDK contract already exists: `connectors/sdk/contracts.py` (`ConnectorLifecycle.test_connection :216`). Imports nothing from `app/` (*reported*: audit §4; this document's AST scan covered `app/` only). **Read-only toward vendor systems** (CEO §14, scope note §4): it reads and pushes to Core; it never writes to or controls a vendor system; the §9 test call is a probe. |

**Shipped in step 18 (2026-12-11):** `connectors/runner/` (`service.py`, `__main__.py`, `Dockerfile`), started with `python -m connectors.runner`; stdlib `ThreadingHTTPServer`, no new dependency. Endpoints: `POST /v1/test-connection` (body `{connector_id, endpoint_url, bearer_token}`, exactly these three strings, body at most 8 KiB, `Content-Length` required) and `GET /health` (`{"status": "ok", "connectors": [...]}`, no secret, no auth). Environment (its own, never read from `app/`): `ANZMA_RUNNER_SECRET` (required, ASCII, at least 16 characters; the process exits without serving if missing), `ANZMA_RUNNER_BIND` (default `127.0.0.1`), `ANZMA_RUNNER_PORT` (default `18112`), `ANZMA_CONNECTOR_ALLOWED_ORIGINS` and `ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS` (same meaning and canonical form as the Core setup check; empty list = every endpoint rejected), `ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS` (comma-separated hosts allowed to resolve to non-public addresses; default empty) and `ANZMA_RUNNER_MAX_PROBES` (concurrent probes, default 4, 1 to 64). The caller proves itself with header `X-Anzma-Runner-Secret` (`hmac.compare_digest`, checked before the body is read). Errors are `{"detail": {"code", "message"}}` with fixed texts: 401 `RUNNER_AUTH_INVALID`, 411, 413 `REQUEST_TOO_LARGE`, 422 (`REQUEST_INVALID`, `CONNECTOR_UNAVAILABLE`, `CREDENTIAL_INVALID`, `ENDPOINT_INVALID`, `ENDPOINT_NOT_APPROVED`, `HTTPS_REQUIRED`), 503 `RUNNER_BUSY` (all probe slots in use), 500 `RUNNER_ERROR`. A failed probe is HTTP 200 with `ok: false`, `error_code: CONNECTION_FAILED` and a fixed message (vendor text is never relayed). The token is held in memory only, never logged or echoed; the vendor call is the connector GET probe (redirects not followed, bounded retries) with a single attempt (no retries), an 8 s time budget, a 10 s overall deadline, a 1 MB response cap, and a concurrency cap whose slot is held until the worker really ends. SSRF: the host is resolved once and refused if any address is loopback, private, link-local (including the metadata address), CGNAT, unspecified, reserved or multicast (unless the host is in `ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS`); the connected peer address is checked again before any request bytes are sent, so DNS rebinding cannot swap it; this applies even when the origin is on the allow-list. Tests: `tests/unit/test_connector_runner.py`. **Not done:** TLS on the runner listener (G-117), a compose service.

**Core side shipped in step 19 (2026-12-11):** see section 9. `app/api/connector_setup_api.py` no longer imports `connectors`; it calls the runner over HTTP (httpx, already a dependency). Settings: `ConnectorSettings.runner_url` (`ANZMA_RUNNER_URL`, empty = not configured), `runner_secret` (`ANZMA_RUNNER_SECRET`, `repr=False`), `runner_timeout_seconds` (`ANZMA_RUNNER_TIMEOUT_SECONDS`, 11 to 60, default 15). The runner port must stay on an internal network; TLS or mTLS is required when the hosts differ (G-117, `deploy/examples/.env.example`). Tests: `tests/unit/test_connector_setup_runner_call.py`.
| UI / Console | The public REST/JSON API plus Socket.IO `new_alert`. The OpenAPI schema is its contract. |
| App shell | `Container` + `build_container(settings, overrides=)` (§5); `app/shell/health.py` (`BoxHealth`, `Check`). Shipped in step 9. |

---

## 3. Target folder layout (approved by owner 2026-12-08)

```
app/
  main.py                         # shell: settings -> container -> routers -> ASGI app (wiring only, step 22)
  shell/        container.py  lifecycle.py  health.py         # App shell box
  api/          <box>_api.py ...  _http_errors.py             # HTTP edge: thin routers, NOT part of any box
  boxes/
    config/     api.py  settings.py
    db/         api.py  errors.py  impl/  migrations/
    model/      api.py  errors.py  impl/  prompts/
    identity/   api.py  errors.py  impl/
    ingestion/  api.py  errors.py  impl/
    analytics/  api.py  errors.py  impl/
    alerts/     api.py  errors.py  impl/
    chat/       api.py  errors.py  impl/
    dashboards/ api.py  errors.py  impl/
    ui/static/                                                   # today app/dashboard/static (URLs unchanged)
connectors/    # separate process (runner + sdk + reference_rest), imports nothing from app/
tests/contract/<box>/  tests/fakes/<box>.py
```
`api.py` is the **only public module** of a box: the Protocol(s), `CONTRACT_VERSION`, plain-data DTOs, and the re-exported error classes. `errors.py` holds the typed errors. `impl/` is private. `__init__.py` files are empty (no re-exports), so every import is explicit and checkable.

**Why this convention.** (1) One folder per box makes the import guard a path rule (`app/boxes/X/impl` may only be imported from X and `shell/container.py`). (2) Today a box is scattered over `domain/`, `services/`, `repositories/`, `adapters/`, `api/`, `security.py` and `main.py` (Identity touches all of them), so "all code inside its folder" (DoD b) cannot be checked by folder. (3) Routers stay in `app/api/` — the folder CEO §15 already names — as a thin edge that depends only on API boxes (R3-10).
*Assumption A1:* DoD (b) "all the box's code inside its folder" excludes the HTTP edge in `app/api/`. If the owner wants routers inside the box, the edge rule in §4 changes to "a box's router may import its own `impl`".

---

## 4. Allowed import edges

Rule 0: **nothing imports another box's `impl/`.** A box may import another box only through `app.boxes.<other>.api`. Any box may import `app.boxes.config.api`.

| importer ↓ \ may import API of → | config | db | model | identity | ingestion | analytics | alerts | chat | dashboards |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| config | – | | | | | | | | |
| db | ✓ | – | | | | | | | |
| model | ✓ | | – | | | | | | |
| identity | ✓ | ✓ | | – | | | | | |
| ingestion | ✓ | ✓ | | ✓ | – | | | | |
| analytics | ✓ | ✓ | | ✓ | | – | | | |
| alerts | ✓ | ✓ | ✓ | ✓ | | ✓ | – | | |
| chat | ✓ | | ✓ | ✓ | | ✓ | | – | |
| dashboards | ✓ | ✓ | | ✓ | | ✓ | | | – |

Other layers:
- **`app/api/` (routers):** may import every box's `api.py` (types, errors), `shell.container`, FastAPI. Receive box objects only through the Container (§5). May not import `impl/`, drivers, `os.environ`, or another router's private helpers (today: `frontend_api._alert` is imported by `alert_stream_api.py:7` and `main.py:1018`).
- **`app/shell/` and `main.py`:** only `container.py` may import `impl/` (to construct).
- **Connector runner (`connectors/`):** imports nothing from `app/`; talks to Core by HTTP only. Core imports nothing from `connectors/` (today violated: `connector_setup_api.py:14`, `connector_management_api.py`).
- **Drivers (`psycopg`, `psycopg2`) and SQL:** only inside `app/boxes/db/` (shrinking allowlist until step 20). `os.getenv/os.environ`: only inside `boxes/config`.
- **Tests:** unit tests may import `impl/` of the box under test; contract tests import only `api.py` + fakes.

**Differences from the audit's §6 "May call" column (correction):** Alerts also calls Model (`pipeline.explain_alert` takes a `ModelProvider`, `pipeline.py:37`); Chat does **not** call DB (no SQL in chat, step 16); Ingestion does not call Analytics.
**Today's known violations** (seed the step-3 allowlist; each leaves the list when its box step lands): domain -> DB adapter (`alert_engine.py`, `evidence.py`, `incident_engine.py`, `pipeline.py` import `db_adapter`); Analytics -> Alerts (`maintenance_candidates.py` imports `alert_config`); Analytics -> Alerts/Model (`validation.py:19-22` imports `explanation`, `recommendations`, `grounding`, `ModelProvider`); Chat -> Alerts (`chat_lite` imports `alert_config` and `recommendations`; the `pipeline` import and the uncalled `_explain_by_pipeline` were removed in step 6; stays a known violation while the O2 fallbacks stay, §12a; since step 16 it is `app/boxes/chat/impl/answers.py` -> `app.boxes.alerts.api`, and `alert_config.T` is read from the Config box instead); DB -> Analytics constants (`database_api.py:11`, `dashboard_core_pg.py:25` import `FAULT_RECOVERY_PAIRS`/`NOT_COUNTED_EVENTS` from `domain/analytics/equipment_health`); route -> route (above); Core -> `connectors` (above; since step 19 only the unwired `connector_management_api`, 3 entries, O3). **Enforced by** `tests/unit/test_box_boundaries.py` (step 3; AST scan, stdlib only; every `app/` file must be mapped to a box). Known violations are the shrink-only list `tests/unit/box_boundaries_allowlist.txt` (67 entries at `0b2d6be`; its header reconciles the counts with the audit and with this list): when you fix one the test fails and names the lines to delete; a new violation fails and must be fixed, not added. Two transitional rules go beyond the matrix: `DB-INTERNAL` (non-DB code importing `db_adapter`/repositories instead of `database_api`) and the ENV/DRIVER rules; once files move under `app/boxes/`, rule 0 (`R0-IMPL`, `R0-PUBLIC`) applies automatically.

---

## 5. Container shape

```python
# app/shell/container.py — the only place that imports impl/
@dataclass(frozen=True)
class Container:
    settings: Settings
    db: ADB; model: ModelProvider; identity: IdentityAPI; ingest: IngestAPI
    analytics: AnalyticsAPI; alerts: AlertsAPI; chat: ChatAPI; dashboards: DashboardAPI
    def health(self) -> dict[str, BoxHealth]: ...

def build_container(settings: Settings | None = None, *, overrides: Mapping[str, object] = {}) -> Container
```
- **Shipped in step 9 (2026-12-10):** `app/shell/container.py` holds `Container(config, settings, db)` and `build_container(settings=None, *, overrides=None)` (overrides keys `config`, `db`, only; other boxes join as their steps land). `Container.config` is the Config box, `Container.db` the DB box (built from the PG* settings at each use, because tests and runners change them after import), `Container.operational_db` the transitional `ConnectionProvider` that replaced the raw `day2_connect` callable (psycopg2, no connect timeout; `main.day2_connect()` remains as a one-line delegate for the handlers in `main.py`), and `Container.health()` returns `{box: BoxHealth}`: it never raises, a box that raises or reports an unknown status is "down". Routers `dashboard_builder_api`, `analytics_api` and `chat_lite` take `db` (an object with `.connection()`), not a callable; the dead `pipeline`/`inc` parameters of `chat_lite.create_router` were removed. Tests: `tests/unit/test_shell_container.py`, `tests/unit/test_settings_not_serialised.py` (G-39: nothing under `app/` may `asdict`/`vars`/`__dict__` a Settings). `/health` (`{"status":"ok"}`) and `/ready` bodies are unchanged and locked by a byte test; `Container.health()` is not exposed on a route yet.
- **Step 10 (2026-12-10):** `Container.model` = the Model box, built once at `build_container` from `settings.model` by `model_box()` (as `main.py` built `OllamaProvider.from_env()` once at import before); override key `"model"`; `Container.health()` now reports `config`, `db`, `model` (plain dict like the others; the model probe is a network call, so tests override it with `tests/fakes/model.py`). `main.py` no longer has a `model_provider` global or any model import: `/alerts/{id}/explain` and `chat_lite.create_router` get `container.model` (G-50, model part).
- **Step 13 (2026-12-10):** `Container.ingest` = the Ingestion box, built once at `build_container` by `ingestion_box(self.operational_db, rate_limit.ingestion_rate_limiter)` (the box gets only its allowed dependencies: DB connections and the limiter); override key `"ingestion"`; `Container.health()` now reports `config`, `db`, `model`, `ingestion`. `main.py` no longer imports `ingestion` or `rate_limit`; the ingest routes come from `ingestion_api.create_router(container.ingest)` and `POST /events` calls `container.ingest.create_event`. Tests that swap the limiter set `App.container.ingest.limiter`.
- **Step 14 (2026-12-10):** `Container.analytics` = the Analytics box, built once at `build_container` by `analytics_box(self.operational_db)` (replaces the module global `analytics_use_case = AnalyticsUseCase(day2_connect)` of `main.py`); override key `"analytics"`; `Container.health()` now reports `config`, `db`, `model`, `ingestion`, `analytics`. `analytics_api`, `frontend_api` and `chat_lite` get `container.analytics`; `GET /incidents/{id}/evidence` calls `container.analytics.incident_evidence(cur, id)`. The tools' read-only cursor is still opened lazily from the DB box at call time (`impl/readonly.py`).
- **Step 15 (2026-12-10):** `Container.alerts` = the Alerts box, built once at `build_container` by `alerts_box(self.operational_db, self.model, self.analytics, settings.loops)` (build order config -> db -> model -> ingestion -> analytics -> alerts); override key `"alerts"`; `Container.health()` now reports `config`, `db`, `model`, `ingestion`, `analytics`, `alerts`. `main.py` no longer imports the engines or the pipeline: the incident, detection, explanation and manual-write routes come from `alerts_api.create_router(container.alerts, container.ingest)`, `frontend_api`, `freshness_api` and `alert_stream_api` get `container.alerts` (G-50, alerts part), and the live loop is `container.alerts.start_feed(_sink)` / `stop_feed()` in the startup / shutdown hooks (`main._background` is gone). Still wired in `main.py` outside the Container: CORS and the Socket.IO server object (doc 2.7).
- **Step 16 (2026-12-10):** `Container.chat` = the Chat box, built once at `build_container` by `chat_box(self.model, self.analytics, use_llm_default=settings.chat.use_llm_default, db_errors=(*OPERATIONAL_ERRORS, DbUnavailable))` (no DB box: Chat is told the DB error classes only); override key `"chat"`; `Container.health()` now reports `config`, `db`, `model`, `ingestion`, `analytics`, `alerts`, `chat`. `main.py` mounts `chat_lite.create_router(container.chat)` (the router takes only the box).
- **Step 17 (2026-12-11):** `Container.dashboards` = the Dashboards box, built by `dashboards_box(self.operational_db, self.analytics)`; override key `"dashboards"`; `Container.health()` also reports `dashboards`. `frontend_api` gets `container.dashboards` (not `analytics_use_case`, removed); `/dashboard/filters` and `/dashboard/summary` in `main.py` call it.
- **Build order = the import matrix, bottom up:** config -> db -> model -> identity -> ingestion -> analytics -> alerts -> dashboards -> chat. Each impl receives only its allowed dependencies as constructor arguments (e.g. `AnalyticsImpl(settings.db, db, identity)`), never the whole Container.
- **`main.py` (target, step 22):** `settings = load_settings(); container = build_container(settings); api = create_app(container)`. `create_app` mounts one router per box via `router = make_router(container.<box>)`, the static mount and the Socket.IO server, and registers lifecycle hooks. No SQL, no route logic, no module-level globals (today: `_socket_principals main.py:904`, `_background :1007`, `model_provider :57`, `analytics_use_case :554`).
- **Routers** get their box object as a factory argument (replaces the raw callables passed today: `day2_connect`, `pipeline`, `inc` at `main.py:559-565`) or through `Depends(get_container)`.
- **Tests swap fakes** with `build_container(overrides={"model": FakeModel(), "db": FakeDB()})`; routers are built from the resulting Container, so HTTP tests need no database or model. Contract tests (`tests/contract/<box>/`) are parametrised over {real impl on a disposable DB, fake from `tests/fakes/<box>.py`} and must pass on both (DoD d).

---

## 6. Versioning rule (`CONTRACT_VERSION`)

String `"MAJOR.MINOR.PATCH"` in each `api.py`; every box starts at `1.0.0`.
| Change | Bump |
|---|---|
| Remove/rename a method, parameter, DTO field or error class; change a type, a default's meaning, optionality or return shape; reject input that was accepted; change an error's HTTP mapping or stable `code`; change the meaning of a returned value | **MAJOR** |
| Add a method, an optional parameter with a behaviour-preserving default, an optional DTO field, a new error subclass of an existing base | **MINOR** |
| Bug fix or internal change with no signature or documented-behaviour change | **PATCH** (no edit to `api.py` needed) |
- Consumers must ignore unknown DTO fields. A contract test snapshots each Protocol's signatures (`inspect`) and fails if they drift without a version bump.
- The transitional `ConnectionProvider` (§2.2) is outside `CONTRACT_VERSION`; deleting it is not a break.
- HTTP contracts version separately and are **unchanged** by this work: ingest 1.0 (`/api/v1/ingest/*`, `INGESTION_CONTRACT.md`), `/api/v1/analytics/execute`, the public routes.

---

## 7. Box Definition-of-Done conventions

| Item | Rule |
|---|---|
| `health()` | **Boxes return plain data** `{"box", "status", "contract_version", "checks": [{"name", "ok", "latency_ms", "message"}]}` (they may not import the shell); the shell turns it into its own `BoxHealth` (`app/shell/health.py`, unknown status -> "down"). Shape: `BoxHealth(box: str, status: "ok"\|"degraded"\|"down", contract_version: str, checks: tuple[Check,...])`, `Check(name, ok, latency_ms \| None, message)`. Never raises; bounded time (*proposal*: 2 s per check); messages carry no secrets, DSNs, tokens or emails. DB: wraps `database_api.check_ready :450`. Model: a cheap provider probe, never a generation. |
| Typed errors | `errors.py` defines `<Box>Error(Exception)` with `code` (stable UPPER_SNAKE), `message` (safe to show), `retryable: bool`; subclasses per cause (`NotFound`, `Invalid`, `Forbidden`, `Conflict`, `Unavailable`). Boxes never import FastAPI or raise `HTTPException`. |
| Mapping to HTTP | One registry `app/api/_http_errors.py`: class -> (status, body). Defaults: NotFound 404, Invalid 422/400, Forbidden 403, Conflict 409, Unavailable 503, anything else 500 with no detail. **Existing response bodies are kept per route** (they differ today: string `detail` vs `{code,message}` vs the ingestion envelope `IngestionError.response()`); characterisation tests (step 4) lock them. The tuple `DB_ERRORS` (`main.py:277`) becomes `DbUnavailable` -> 503. |
| Logger | `logging.getLogger("anzma.<box>")` with `<box>` in `config, db, model, identity, ingestion, analytics, alerts, chat, dashboards, shell` (today a single `"anzma"` at `main.py:56`). No secrets/PII in log lines; truncate foreign error text (existing practice: `str(exc).strip()[:200]`, `main.py:320`). |
| Settings | A box receives its own `Settings` section through its constructor. No `os.getenv`/`os.environ`/`load_dotenv` outside `boxes/config`. `load_settings(environ)` (§2.1) takes a mapping so tests never touch the process env. Secrets are redacted in `repr`. Defaults must equal today's (tested, step 7). |
| Other DoD items | Work-order Box DoD (a)–(h) applies unchanged; this document's section for the box is updated in the same step ((g)). |

---

## 8. Module map: every file under `app/` -> exactly one box (81 files, `git ls-files app`)

"Layer" = the file's role after its step. *Split* = the file's contents go to more than one place; the **owning box** is where the remainder stays.

### 8.1 Application code
| Path | Box | Note |
|---|---|---|
| `app/main.py` | App shell | **Split (see 8.3).** Today 1,058 lines, mostly not wiring |
| `app/security.py` | App shell | Step 11: only the CORS helpers `configure_cors`, `cors_origins_from_env`, `socketio_cors_origins` are left here (-> Config/shell, step 22); the authentication half is `app/boxes/identity/impl/security.py` |
| `app/boxes/identity/impl/rbac.py`, `auth_service.py`, `account_tokens.py`, `passwords.py`, `email_service.py` | Identity | Step 11: moved unchanged from `app/domain/*` and `app/services/email_service.py` (Ahmed's core, byte-identical bodies; only the imports of each other changed) |
| `app/boxes/identity/impl/authorization.py`, `managed_identity.py` | Identity | Moved in step 11 (still used by `use_case.py` and `connector_management_api.py`); **removed in step 12 (R3-3)** |
| `app/boxes/identity/impl/rate_limit.py` | Identity | Moved from `app/services/rate_limit.py`; the Container passes `ingestion_rate_limiter` (from the Identity api) to the Ingestion box |
| `app/boxes/identity/impl/box.py` | Identity | New in step 11: `IdentityImpl` (`authorize_request`, socket checks, building lookups, `health`) |
| `app/api/auth_api.py`, `app/api/admin_api.py` | Identity (HTTP edge + SQL) | SQL stays in the handlers (not extracted, see 2.4 / G-149); `auth_api.py` now also holds `/auth/session` and `/auth/logout` |
| `app/api/auth_middleware.py` | Identity (HTTP edge) | Step 11: the middleware that was in `main.py`; maps `authorize_request` decisions to 401/403/404/503 |
| `app/api/managed_auth_api.py` | Identity | Unwired; **removed in step 12** |
| `app/boxes/db/impl/connection.py`, `alert_rows.py` | DB | Step 20 slice 3: moved from `app/adapters/database/db_adapter.py` (deleted) |
| `app/boxes/db/impl/dashboard_core.py`, `equipment_health.py` | DB | Step 20 slice 3: moved from `app/repositories/*_pg.py` (deleted); `ALERT_SQL` is in `stored_reads.py` |
| `app/services/database_api.py` | DB | The| `app/boxes/db/impl/stored_reads.py` | DB | Step 20 slice 3: moved from `app/services/database_api.py` (deleted); the dashboard KPI SQL in it is Dashboards' (O1) but physically here; its only public path is `app/boxes/db/api.py` |model_providers/ollama_provider.py`, `app/domain/ai/model_provider.py`) | Model | Step 10 (§2.3) |
| `app/boxes/alerts/**` (was `app/domain/alerts/{alert_config,alert_engine}.py`, `app/domain/incidents/incident_engine.py`, `app/domain/asset_state.py` (now `impl/asset_state_rules.py`), `app/services/{asset_state,freshness,pipeline}.py`, `app/domain/ai/{explanation,recommendations,alert_validation,ai_explainer}.py`, `app/domain/evidence/grounding.py`) | Alerts | Step 15 (§2.7). G-69: the thresholds dict `T` lives in the Config box (`ALERT_THRESHOLDS`); `alert_config.T` is the same object. `ai_explainer` (facade, only tests import it) is still a housekeeping candidate (step 21). `explanation` uses the prompt `app/boxes/model/prompts/alert_explanation.v1.txt` (step 10, O5); `freshness` is run by `scripts/freshness_job.py` (O6) and its failure messages carry the exception type only (G-17) |
| `app/boxes/analytics/**` (was `app/domain/evidence/{evidence,envelope_evidence,numeric_integrity,tool_answer_guard,validation}.py`, `app/domain/tools/*`, `app/domain/operations/*`, `app/services/analytics/*`, `app/services/tool_runner.py`, `app/repositories/tool_readonly_pg.py`) | Analytics | Step 14 (§2.6). R3-11: evidence inside Analytics, cache = empty slot. `numeric_integrity` and `tool_runner` are a Tool Envelope concern; `operational.py` and `operations/*` still have no `app/` importer (housekeeping candidates, not removed) |
| `app/domain/evidence/validation.py` | Analytics + Alerts | **Split in step 14 (O4):** the tool-answer response contract is `app/boxes/analytics/impl/evidence/validation.py`; the alert-explanation flow (`explain_alert`, `validate_explanation`, `assess_*`) is `app/boxes/alerts/impl/alert_validation.py` (moved into the box in step 15) |
| `app/config/freshness_api.py`, `freshness_defaults.py`, `source_liveness.py` | Config | moved in step 7 to `app/boxes/config/` (`impl/settings.py`, `impl/freshness_defaults.py`) |
| `app/config/reference_data.py` | Config | moved in step 7 to `app/boxes/config/impl/reference_data.py` (`SYSTEM_CODES`, static) |
| `app/api/freshness_api.py`, `alert_stream_api.py`, `alerts_api.py` | Alerts (HTTP edge) | Step 15: they take `container.alerts` (no `database_api` callables, no `frontend_api._alert`); `alerts_api.py` is new (incident routes, `/alerts/run`, `/alerts/{id}/explain`, `POST /alerts`, `POST /events`) |
| `app/api/frontend_api.py` | **Split (step 17: calls only `app.boxes.dashboards.api`, `app.boxes.alerts.api`, `app.boxes.db.api`):** `/dashboard/*` routes -> Dashboards; `/alerts*` routes -> Alerts: they use `alerts.alert_page` / `alert_detail` and `alert_view` (kept under the old name `_alert` for the tests) | |
| `app/api/dashboard_builder_api.py` | Dashboards | SQL inside; layout CRUD |
| `app/domain/analytics/equipment_health.py` | (removed) | G-68 (2026-12-10): `FAULT_RECOVERY_PAIRS`, `FAULT_EVENTS`, `NOT_COUNTED_EVENTS` moved to `app/boxes/config/impl/reference_data.py` (Config box, re-exported by `config/api.py`); Analytics and the DB files import them from the Config box (allowed edges), so the two db -> analytics EDGE entries are gone |
| `app/api/analytics_api.py` | Analytics (HTTP edge) | |
| `app/boxes/chat/**` (logic was `app/api/chat_lite.py`) | Chat | Step 16 (§2.8): `impl/answers.py` (routing, answers, fallbacks), `impl/box.py` (`ChatImpl`). The fallbacks' SQL went to `app/boxes/analytics/impl/chat_reads.py` (Analytics, transitional, O2) |
| `app/api/chat_lite.py` | Chat (HTTP edge) | Step 16: thin router over `container.chat` (`POST /chat`, `GET /chat/questions`; error mapping only) |
| `app/api/chat_facts.py` | Chat | **Removed in step 6 (R3-5)** |
| `app/boxes/ingestion/**` (was `app/services/ingestion.py`, `app/domain/identity/__init__.py`, `app/repositories/identity_pg.py`) | Ingestion | Step 13 (§2.5). `identity_pg` works on the caller's cursor (`atomic` is a SAVEPOINT), it does not open a connection |
| `app/api/ingestion_api.py` | Ingestion (HTTP edge) | New in step 13: the two ingest 1.0 routes, their request models and the ingest validation-error handler, moved out of `main.py` |
| `app/api/connector_setup_api.py` | Ingestion (Source Registry facade) | Core side of test-connection; **step 19: calls the runner over HTTP, no `connectors` import** (§9). Keeps `_approved_origin` as a Core pre-check (the runner is authoritative); `connector_management_api` still imports it |
| `app/api/connector_management_api.py` | Ingestion | **Unwired**; runs syncs in Core, breaks R3-12; fate = O3. Still imports `connectors.reference_rest.connector` (`ReferenceRESTConnector`, `ConnectorError`, `run_checkpointed_sync`), `connectors.reference_rest.checkpoint` (`SyncCheckpointStore`), `connectors.sdk` (`ConnectorManifest`) = the 3 remaining CORE-CONNECTORS allowlist entries, and `connector_setup_api._approved_origin` (1 ROUTER-PRIVATE) |

### 8.2 Static UI (UI / Console box; served by the shell from `app/dashboard/static`, today `main.py:279,284-292`)
`app/dashboard/static/`: `account-token.html`, `account-token.js`, `auth.js`, `chart.umd.js`, `chat-widget.css`, `chat-widget.js`, `chat.html`, `dashboard.html`, `setup.html`, `style.css` — all **UI / Console**. They are Ahmed's front end (R3-7): moved only, not edited. `setup.html:64` calls `POST /api/v1/connectors/test-connection`.
No simulator under `app/`: the simulators live in `connectors/reference_simulator/` (Connector box).

### 8.3 What is inside `main.py` today -> where it goes
| Lines | Content | Target box (step) |
|---|---|---|
| 1–58 | imports, `load_dotenv`, provider/CORS/auth-flag globals | Config + shell (7, 9; step 9: `container = build_container()`, `SETTINGS = container.settings`) |
| 61–274 | auth middleware incl. scope SQL (`:128-252`) and `audit_log` insert (`:254`) | Identity (11): **done**; HTTP mapping in `app/api/auth_middleware.py`, scope SQL + audit insert in `IdentityImpl.authorize_request` |
| 277–305 | `DB_ERRORS`, `day2_connect` (raw psycopg2) | DB (8) |
| 284–292, 308–322 | static pages, `/health`, `/ready` | shell (9, 22) |
| 325–354 | `/auth/session`, `/auth/logout` | Identity edge (11): **done**, moved verbatim into `app/api/auth_api.py` |
| 357–389 | `/dashboard/filters`, `/dashboard/summary` | Dashboards (17; routes stay in `main.py`, call `container.dashboards`) |
| 392–478 | incidents, status, explain | Alerts (15): **done**, `app/api/alerts_api.py` + `AlertsImpl` |
| 481–546 | `/ask` + `AskRequest` | **deleted** (6) |
| 551–565 | router wiring, `analytics_use_case` | shell (9: routers get `container.operational_db`; the `analytics_use_case` argument is gone since step 17: `frontend_api` takes `container.dashboards`). Step 16: the chat router takes `container.chat` only (no `db`, `db_errors`, model or analytics arguments) |
| 568–748 | ingestion models, routes | Ingestion (13): **done**, `app/api/ingestion_api.py` |
| 750–761 | `/alerts/run` | Alerts (15): **done**, `alerts_api.py` |
| 763–902 | `POST /alerts`, `POST /events` | Alerts (15): **done**, both routes and `AlertCreate` / `EventCreate` are in `app/api/alerts_api.py` (shared request validation); `POST /alerts` logic is `pipeline.create_alert` behind `AlertsAPI.create_alert`; `POST /events` still calls `IngestAPI.create_event` |
| 903–1043 | Socket.IO, delivery authz, detection loop | Alerts (15) **done**: `deliver`, `start_feed` / `stop_feed` in the box; the server object, the socket registry, `connect` / `disconnect` stay in `main.py`; step 11 moved `_socket_alert_decision` and `_load_socket_user_authorization` into the Identity box (`alert_delivery_decision`, `load_socket_authorization`, `authenticate_socket`) |
| 1046–1058 | startup/shutdown, `asgi_app` | shell (9, 22) |

### 8.4 Dead code and housekeeping (step 21, each item needs owner approval; **not mapped here**)
- `legacy/{chat_api,chat_engine,dashboard_api}.py` — outside `app/`, imported by nothing (audit §5, *reported*).
- `ai_explainer.py`, `services/analytics/operational.py` (above), duplicate `014_*` migration, `explanation_source IN ('ollama','fallback')` vendor name in the schema (`anzma_schema_and_seed.sql:99`, audit §3).

---

## 9. `/setup` "Test connection" after step 19 (Option B approved by owner 2026-12-08)

**Today.** `POST /api/v1/connectors/test-connection` (`connector_setup_api.py:67`; policy `connectors.test`, `rbac.py:153`) validates a ≤8 KiB body, then checks `principal.grants` against `connectors.manage` (`:85-90`) — but a signed-in user's `Principal` (`auth_service.py:89-96`) has no `grants`, so this path is broken for signed-in users (*reported*; read from code, not run). It checks the endpoint origin against `ANZMA_CONNECTOR_ALLOWED_ORIGINS` (`:51-60`) and runs `ReferenceRESTConnector(origin, credential).test_connection` **inside Core** in a thread (`:102`), returning `{connector_id, ok, checked_at, latency_ms, capabilities, error_code, message}` (`:105-109`). Core imports `connectors` (`:14`), which R3-12 forbids.

**Option B — recommended (minimal): synchronous call from Core to a runner HTTP endpoint.**
1. Browser -> Core `POST /api/v1/connectors/test-connection` (same URL, body, response shape; `setup.html` unchanged).
2. Core, as today, caps the body, checks permission via A-Identity (`connectors.test`, scoped to building+system; this replaces the broken `grants` call, closing the R3-3 "test-connection crash").
3. Core calls the runner: `POST <RUNNER_URL>/v1/test-connection` with `{connector_id, endpoint_url, bearer_token}` over HTTPS/private network, authenticated by a service secret held in Settings (`connectors` section). Credential travels in memory only: **not written to the DB, not logged**.
4. The runner enforces the origin allow-list and HTTPS rule (egress policy belongs where the outbound call is made, CEO §5), runs the existing `test_connection`, returns the same fields.
5. Core relays the response unchanged and adds `latency_ms` of the whole round trip. Hard timeout (value to be agreed); runner unreachable -> `503 RUNNER_UNAVAILABLE` (new code, sanitized).
- *User sees:* the same "checking..." state and result card as today (ok/failed, latency, capabilities, sanitized message). New: a distinct "connector service is not reachable" message, so it is not confused with a bad endpoint.
- *Cost:* the runner needs one small inbound HTTP listener; Core needs the runner address + secret in Settings; one new typed error. No new table, no migration.

**Option A — alternative: job row + runner polls.** Core inserts a `connector_test_requests` row (new table, new migration), the runner polls, writes the result, and the UI polls for it. Runner needs no inbound port, but: the credential must be stored (encrypted, as migration 022 does) even briefly, the UX becomes asynchronous (spinner + status polling), and it adds schema. Choose A only if the deployment forbids an inbound runner port.

Owner decisions 2026-12-08: **Option B**; allow-list in the runner; keep the current route and the building/system-scoped `connectors.test` permission (a departure from CEO §6, see §10). Still to settle in step 19: timeout value, runner auth secret; whether the runner endpoint also serves the unwired management flow (O3).

**Runner side shipped in step 18 (details in §2.10).** Step 19 must do on the Core side: (1) replace `ReferenceRESTConnector(...)` and the `connectors` import in `connector_setup_api.py` with an HTTP call to `ANZMA_RUNNER_URL` + `/v1/test-connection` (new Config-box setting; plus the shared secret, sent as `X-Anzma-Runner-Secret`, via the `connectors` settings section, never logged, `repr` hidden), keeping the same route, body cap and `connectors.test` permission check; (2) drop the Core-side allow-list check (the runner owns it) or keep it only as a UI hint, and move `ANZMA_CONNECTOR_ALLOWED_ORIGINS` / `_ALLOW_HTTP_ORIGINS` to the runner environment in compose/`.env.example`; (3) relay the runner JSON, add the round-trip `latency_ms`, map the runner `detail.code` 422s to the existing Core error codes, map 401/5xx/connection error/timeout to `503 RUNNER_UNAVAILABLE`, and map 503 `RUNNER_BUSY` to a retry-later message; set a hard Core-side timeout above the runner 10 s deadline (suggest 15 s); (4) deploy the runner on an internal network only: its port must never be published, and TLS or mTLS is required if Core and the runner are on different hosts (G-117, the secret and the bearer token travel on this link); add it as a service (disposable stack first) and remove the 4 CORE-CONNECTORS allowlist entries.
**Core side shipped in step 19 (2026-12-11).** What was built, against the list above: (1) done: `POST <ANZMA_RUNNER_URL>/v1/test-connection` with `X-Anzma-Runner-Secret`, body `{connector_id, endpoint_url (the canonical origin), bearer_token}`; same route, body cap (8 KiB), request and response shape (`setup.html` unchanged). Hard Core timeout `ANZMA_RUNNER_TIMEOUT_SECONDS` (default 15, `asyncio.wait_for` over the whole call, redirects not followed, no proxy from the environment, runner answer capped at 64 KiB). (2) Decided: Core **keeps** `_approved_origin` as a cheap pre-check (same 422 codes as before; the runner is authoritative and re-checks), so both processes need the two origin lists (documented in `.env.example`); not dropped because `connector_management_api` (O3) still uses it. (3) Relay: the result is built from the runner's `ok` and `capabilities` only; messages are Core's fixed texts, `error_code` is `CONNECTION_FAILED` on a failed probe, `latency_ms` is the Core round trip. Runner 422 with a known code -> Core 422 with that code and Core's own text; runner 503 `RUNNER_BUSY` -> `503 RUNNER_BUSY`; connection error, timeout, 401 (secret mismatch, logged for the operator without the secret), other 4xx/5xx, a malformed answer or no runner configured -> `503 RUNNER_UNAVAILABLE` with the message "The connector service is not reachable." (no exception text, no URL). (4) Compose (G-126): `runner` service in `deploy/compose/docker-compose.yml`, profile `runner` (opt-in, so existing stacks and `run_integration.sh` are unchanged), built from `connectors/runner/Dockerfile`, `expose` only (no `ports:`, never publish it), secret from `ANZMA_RUNNER_SECRET` (no default, not `:?` because compose interpolates every service even when its profile is off; the runner itself exits without a valid secret), healthcheck `GET /health`. The `api` service gets `ANZMA_RUNNER_URL` (default `http://runner:18112`), `ANZMA_RUNNER_ALLOW_HTTP_HOSTS=runner` (the explicit http opt-in), `ANZMA_RUNNER_SECRET`. TLS or mTLS across hosts (G-117): `.env.example` and `ANZMA_RUNNER_CA_FILE`; not tested. (5) Origin lists (G-127): one YAML anchor (`x-connector-origins`) feeds both services the same two variables; Core's pre-check is kept on purpose (the characterisation golden expects 422 without a runner). (6) Settings validation (load time, Config box): `ANZMA_RUNNER_URL` must be http(s) with host, no userinfo/path/query/fragment, and https unless the host is loopback or in `ANZMA_RUNNER_ALLOW_HTTP_HOSTS`; the secret must be ASCII and at least 16 characters; otherwise the runner counts as not configured (503, a warning without the value). (7) Capabilities shown to the user are filtered to the fixed list `KNOWN_CAPABILITIES` (= the reference manifest, checked by a test). Permission (G-125, solved without Identity changes): the middleware (policy `connectors.test`, `rbac.py:157`) refuses users without it and narrows their scopes to the roles granting it; the handler resolves `building_code` with `database_api.get_building_id` (the call the Dashboards box uses; `database_api` is the allowed DB-box call point, the allowlist did not grow) and applies `Authorization.allows_scope(building_id, system)`. Unknown system -> 422 `SYSTEM_INVALID`; unknown building -> 422 `BUILDING_UNKNOWN` for an account that may test that system in any building, 403 for others (no oracle); DB error -> 503 `AUTHZ_UNAVAILABLE`; everything else not provably allowed -> 403 `CONNECTOR_SCOPE_DENIED`. The old `principal.grants` check is gone. **G-133 (open, Identity step 11):** the middleware writes `api.access_granted` for this route before the handler runs, so a handler-level 403 is audited as granted (only logged); no audit helper exists outside `main.py`'s inline insert.

---

## 10. Departures from CEO §3 / §4 / §15

| CEO text | What we do instead | Decision | Reason |
|---|---|---|---|
| §3 diagram + §4: separate **Evidence + Result Cache** box | Inside Analytics (`evidence.py`, `envelope_evidence.py`, `tool_answer_guard.py`; cache = empty slot) | **R3-11** | Same functions, fewer boxes; evidence is only reachable through analytics results |
| §4/§15: `app/services/query_gateway` (authorization, bounds, tracing, approved tools) | Scope enforcement in Identity (`authorize_request`); tool routing + approved tools in Chat/Analytics (`run_tool`, registry) | **R3-11** | Avoid a box that only forwards calls |
| §15: `app/connectors/{contracts.py,registry.py,runner.py,reference_rest/}` | Runner is a separate process under top-level `connectors/`; only the Source Registry lives in Core (Ingestion) | **R3-12** | CEO §5 itself requires a separate process/container; §15 and §5 conflict, §5 wins |
| §4/§15: `app/services/{reports,dashboards,alert_stream}` and `app/api/{...}` as services | One folder per box under `app/boxes/`, routers in `app/api/` | **Owner approved 2026-12-08**; departs from CEO §15 "keep existing app paths... unless the tests show a necessary change" | A box scattered across `domain/services/repositories/adapters` cannot be guarded by path (§3) |
| §4: `app/domain/identity` = asset mapping | Kept as asset identity mapping inside Ingestion; "Identity" box = Identity & Access | no decision id — naming, needs owner OK | Avoid two meanings of "identity" |
| §3: "Report Service" | Reports = empty slot inside Dashboards & Reports | work-order box list | No report code exists; no new features (work order "Not in this work order") |
| §3/§6 transport | In-process Protocols + Container; REST/JSON for front end/connectors; Socket.IO for live alerts only | **R3-10** | 2 engineers, one deployment (audit §6) |
| §4/§10: query gateway "bounds, time zone, tracing" + per-query audit record | Bounds + time zone in Analytics; per-query audit record + tracing in Chat | **Owner decision 2026-12-08** | Analytics validates the parameters; Chat receives every question |
| §4: `app/domain/identity` mappings owned by Ahmed | Mapping code sits in Ingestion; **Ahmed stays its owner** | **Owner decision 2026-12-08** | Person mapping is privacy-sensitive (CEO §14) |
| §6: `POST /api/v1/connectors/{id}/test`, admin only | Keep `POST /api/v1/connectors/test-connection` with `connectors.test` scoped to building + system (§9) | **Owner decision 2026-12-08** | Same URL for `setup.html`; finer scope than admin-only; CEO §6 routes are marked PROPOSED |

Not departures: CEO §5 (separate runner), §6 ingest 1.0 route. (The `app/boxes/` move is a departure from CEO §15: row 4 above.)

---

## 11. Order of work and gates
Follows the work order (steps 3–22). This document is updated in each box step ((g)): signatures that say "fixed in step N" (Identity admin, Chat, Dashboards layouts) are frozen then, and `CONTRACT_VERSION` stays `1.0.0` until a box is released (end of its step). Old docs: `docs/MODULAR_ARCHITECTURE.md` and `docs/REPOSITORY_RESTRUCTURE_PLAN.md` carry a "Superseded" banner. `docs/ARCHITECTURE.md` and `docs/CONNECTOR_ARCHITECTURE.md` were read but **not edited**; their module paths will go stale as boxes land (recommendation: refresh in step 24).

---

## 12. Open questions (decided 2026-12-08 except O12; see §12a)

| # | Question | Where it bites | Proposed default (assumption) |
|---|---|---|---|
| O1 | Who owns dashboard KPI queries (`database_api.get_dashboard_overview/trends/summary`, `AnalyticsUseCase.dashboard_*`)? Audit §7 says "into Analytics"; work order step 17/step 0 say M1 is fixed "inside the Dashboards box". | Steps 14, 17 | Dashboards owns them; Analytics keeps `execute` + `equipment_health` |
| O2 | After step 6 the live `/chat` path still runs raw-SQL deterministic fallbacks (the `chat` route of `chat_lite.create_router`: alert counts, camera, metric, incident list) through `day2_connect`/`_run_readonly_sql`. R3-5 removes only `/ask` and `chat_facts`; step 16 says "no SQL in chat". Remove them, move them behind A-Analytics as typed queries, or allowlist them? | Steps 6, 16 | None: needs owner decision (changes answers) |
| O3 | Fate of the unwired `connector_management_api.py` + migration 022 (source secrets, sync runs, discovered assets). Core must not run syncs (R3-12). **Also:** 022 has foreign keys to the 016 `app_users` table (`022:33,53,62`), so the step-12 migration `023` that drops 016 will fail or cascade unless 022 is changed first. | Steps 12, 13, 19 | Keep the tables out of Source Registry v1; decide before writing 023 |
| O4 | `validation.py` mixes the tool-answer response contract (needed by `tool_answer_guard.py`) with alert-explanation flow (needs `explanation`, `recommendations`, `grounding`, `ModelProvider`). `alert_config` is read by Analytics (`maintenance_candidates.py`) and Chat. Both break the §4 matrix. | Steps 14, 15, 16 | Split `validation.py` move-only (contract + constants -> Analytics; explanation flow -> Alerts); expose `alert_config` read-only through A-Alerts or move it to Config |
| O5 | Ownership of the alert-explanation prompt (`explanation.py`): Model box ("prompts in versioned files", step 10) or Alerts? Model cannot import Alerts. | Step 10 | Alerts owns the use case; prompt text lives in a versioned file loaded through A-Model |
| O6 | Does freshness/liveness (`freshness.py`, `freshness_api.py`, `/data-gaps`) belong to Alerts or to its own box? CEO §3 groups "Event / Alert / Freshness Services". | Step 15 | Alerts |
| O7 | Which endpoint exposes box health? Work order step 9 says `/health` aggregates `health()`, but `/health` is liveness-only and public (`main.py:308-311`) and `/ready` returns a fixed body (`:321`); behaviour must stay unchanged. | Step 9 | Keep both bodies byte-identical; add an authenticated admin route for box health (new route: needs OK) |
| O8 | Are HTTP routers part of a box for DoD (b)? (A1 in §3.) | Every box step | No: routers are the HTTP edge in `app/api/` |
| O9 | Which step moves `app/dashboard/static` to `app/boxes/ui/static`? Not in the work order. | Step 22 | Step 22 (URLs unchanged); static files are Ahmed's front end |
| O10 | Test-connection design (§9): B vs A, allow-list location, timeout, runner auth secret. | Step 19 | B, allow-list in runner |
| O11 | Legacy `POST /alerts` and `POST /events` (`main.py:802,862`): kept as-is, owned by Alerts / Ingestion respectively? Nothing documents who uses them. | Steps 13, 15 | Keep, move only |
| O12 | Written CEO confirmation of R3-10/11/12 (decisions are verbal, `PHASE1_SCOPE...md` header) — carried from the scope note's open question 3. | Doc approval | — |

### 12a. Owner decisions (Amr, 2026-12-08, accepting the recommendations after the step-2 audit)
| Item | Decision |
|---|---|
| Folder layout (§3) | Approved; recorded as a departure from CEO §15 (§10) |
| O1 | Dashboards owns the dashboard KPI queries; Analytics keeps `execute` + `equipment_health` |
| O2 | Keep the chat SQL fallbacks for now (no behaviour change); removal is a separate, later behaviour change. Chat -> Alerts stays a known violation until then. Owner decided 2026-12-09 that R3-5 governs the former `chat_facts` question types (status, building, fault, issue, critical alerts): their fallbacks were removed and they get the out-of-scope reply; the other fallbacks stay. |
| O3 | Settle before step 12: the engineer proposes the exact migration `023` (including the 022 foreign keys to `app_users`) at step 12; owner approves it then |
| O4, O5, O6, O9, O11 | Proposed defaults in §12 accepted |
| O7 | `/health` and `/ready` bodies unchanged and public; add one authenticated admin route for box health |
| O8 | Routers stay in `app/api/`, outside the boxes (A1 holds) |
| O10 | Option B, allow-list in runner, current route + scoped permission kept (§9) |
| Query gateway duties | Bounds + time zone -> Analytics; per-query audit record + tracing -> Chat |
| C4 module flags | **Open**: location (Config at deploy time vs a DB-backed setting edited in the admin screen) and enforcement point; likely customer-edited |
| Asset/person mapping code | Inside Ingestion, owned by Ahmed (CEO §4) |
| Reserved slots | C1 KPI builder (Analytics), R3-3 extension (Identity, Ahmed), C5 incident presentation (Alerts) |
| O12 | **Open, Amr's action**: written CEO confirmation of R3-10/11/12 |
| "Identity" naming (§1 naming trap, §10 row 5) | Not decided separately; consistent with the mapping-owner decision. Confirm if needed |

---

## 13. What was verified for this document
- **Verified (read in code at `073d282`):** every file:line above was read or located by grep; the import map in §4/§8 comes from an AST scan of all 71 `.py` files under `app/` (module -> `app.*`/`connectors.*` imports), so "no `app/` importer" statements for `freshness.py`, `operational.py`, `event_vocabulary.py`, `integrity_rules.py` and the cross-box violations are checked, except `scripts/` and `tests/` usage which was grepped by name.
- **Reported, not re-checked:** SQL counts (26 files + 8 scripts), `legacy/` unused, `chat_lite.py:151,584` model options, `db_adapter` driver choice (audit).
- **Not verified:** nothing was run (no tests, DB, Docker, network). `principal.grants` breakage at `connector_setup_api.py:87` is from reading, not execution. Graph (`graphify-out`) was not used for this draft; direct reads and the AST scan were used instead.
