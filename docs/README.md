# Anzma AI Insight

Anzma AI Insight is a locally hosted smart-building operations demo. It brings telemetry and events from five building systems into one PostgreSQL database, detects operational problems, groups related alerts into incidents, and presents asset health and incident history in a dashboard.

The repository is a **simulated-data demo**, not a production building-management system. User-facing REST and Socket.IO routes require a per-user session and RBAC; `ANZMA_API_TOKEN` is a machine credential limited to `POST /events` and `POST /alerts/run`, while ingestion uses separate per-source keys. The static dashboard still has a legacy token prompt and needs a separate frontend update before browser sign-in works there. There is no direct live-device connection or equipment control. Recommendations are informational; the platform does not operate building equipment.

## What the platform does

1. Loads buildings, locations, systems, assets, metric and event catalogues, and synthetic history into PostgreSQL on the first start of an empty database volume.
2. Runs alert detection at startup and periodically afterward (default: every 60 seconds). Detection is idempotent: an existing alert is not inserted again.
3. Groups related alerts into incidents that operators can acknowledge or resolve.
4. Shows active alerts, incident history, asset health, system health, trends, and evidence in a browser dashboard.
5. Explains alerts with a local Ollama model when enabled. If the model is unavailable or its answer fails grounding checks, the platform can return a deterministic explanation based on stored evidence.

`app/main.py` is 12 lines of wiring: it builds the Container and the app. The app itself (CORS, auth middleware, routers, Socket.IO live-alert server, startup and shutdown hooks) is built by [`app/shell/app.py`](../app/shell/app.py), and the Container that creates the boxes is [`app/shell/container.py`](../app/shell/container.py). The code is split into black boxes under [`app/boxes/`](../app/boxes/) (`app/boxes/<box>/{api.py, errors.py, impl/}`); the routers in [`app/api/`](../app/api/) are the thin HTTP edge that call the boxes. See [`docs/BLACK_BOX_ARCHITECTURE.md`](../docs/BLACK_BOX_ARCHITECTURE.md). Detection and persistence are coordinated by [`app/boxes/alerts/impl/pipeline.py`](../app/boxes/alerts/impl/pipeline.py) and [`app/boxes/alerts/impl/alert_engine.py`](../app/boxes/alerts/impl/alert_engine.py); all SQL and drivers are inside the DB box ([`app/boxes/db/impl/`](../app/boxes/db/impl/)).

## End-to-end workflow

```mermaid
flowchart LR
    SRC["Seeded or submitted observations"] --> ASSET["Asset identity and system compatibility"]
    ASSET --> FACTS["PostgreSQL telemetry_records and event_records"]
    FACTS --> RULES["Alert rules"]
    RULES --> ALERTS["Alerts linked to assets"]
    ALERTS --> INCIDENTS["Incidents grouped by asset, system, location, and time"]
    FACTS --> HEALTH["Asset health calculation"]
    ALERTS --> HEALTH
    INCIDENTS -->|"acknowledge / resolve updates linked alerts"| ALERTS
    HEALTH --> DASH["System status, health chart, equipment table"]
    ALERTS --> DASH
    INCIDENTS --> DASH
    FACTS --> TRENDS["Event and telemetry trend charts"]
    TRENDS --> DASH
```

The database stores telemetry and event observations separately. Both belong to an asset, and the reference catalogues validate that a metric or event type is compatible with that asset's system. The canonical schema and reference data are in [`db/init/anzma_schema.sql`](../db/init/anzma_schema.sql); the synthetic demo data (not loaded on a client install) is in [`db/init/anzma_demo_seed.sql`](../db/init/anzma_demo_seed.sql); fresh Compose installs initialize through migration 012 and then run all unapplied numbered migrations through the one-shot `migrate` service.

## Systems and their assets

The demo seeds 12 assets across five systems. Each system has its own compatible measurements and events; actual seeded metric coverage varies by system. A shared location alone does not make two different systems one incident.

| Dashboard system | Seeded assets | Example observations and fault/recovery events |
|---|---|---|
| **HVAC** | Air Handler 1, CRAC Unit 1, Chiller 1 | Temperature, humidity, and power telemetry; `hvac_fault` / `hvac_recovered`. CRAC Unit 1 is used in the cooling-failure scenario. |
| **Network** | Core Switch 1, Access Point Lobby, Annex Switch | CPU load, packet loss, and bandwidth utilization; `link_down` / `link_up`. |
| **Access control** | Main Door Reader, Server Room Reader | Door-forced, door-held-open, and access-denied events. The seeded catalogue has no generic close event for every access event, so incident resolution is the operator's acknowledgement that the related problem was handled. |
| **CCTV** | Lobby Camera, Control Room Camera | Camera FPS telemetry, camera offline/online events, and heartbeats. `camera_offline` / `camera_online` is a paired fault/recovery signal; silence and stale heartbeat data also affect health. |
| **Fire alarm** | Fire Panel Main, Smoke Detector Server Room | Smoke-level telemetry and `fire_alarm_triggered` / `alarm_cleared` events. |

The system catalogue, asset names, metric/event names, and compatibility rules are defined by the database seed. The dashboard translates database codes such as `NETWORKING` and `ACCESS_CONTROL` into the labels **Network** and **Access control** in [`app/api/frontend_api.py`](../app/api/frontend_api.py).

### How alerts become incidents

- An **alert** is a detection by one rule on one asset. It has a severity (`info`, `warning`, or `critical`), evidence, and a lifecycle status.
- An **incident** is the operator-facing record that groups related alerts. The current grouping rule links alerts on the same asset, or on the same system type in the same location, when their time ranges overlap or are within 15 minutes.
- Alerts from different systems are not grouped just because they share a room. For example, a switch and a door reader in the same server room are not automatically treated as one incident.
- Incident severity is the highest severity among its linked alerts.
- The lifecycle is `open → acknowledged → resolved`; `resolved` is final. Acknowledge and Resolve update the incident and its linked alert records in the same transaction. The grouping and lifecycle rules are implemented in [`app/boxes/alerts/impl/incident_engine.py`](../app/boxes/alerts/impl/incident_engine.py).

## Understanding dashboard status and charts

The dashboard has several views because event volume, asset condition, and incident workflow answer different questions. They share asset identities and refresh after an incident status change, but their numbers are not interchangeable.

### System status and System health chart

The system tiles summarize the health of the assets in each system. The stacked **System health (assets by status)** bar chart shows those same asset counts:

- **Green / OK:** assets currently classified as normal.
- **Amber / Warning:** assets with an active warning alert or warning fault, a recent unresolved warning event, or a data-freshness problem.
- **Red / Critical:** assets with an active critical alert or fault condition.
- **Gray / No data or Unknown:** assets with no recent reporting or no reporting history, when those categories are present.

The shared health rules are in [`app/boxes/db/impl/dashboard_core.py`](../app/boxes/db/impl/dashboard_core.py). The per-asset equipment-health response applies the same alert and recovery relationships in [`app/api/frontend_api.py`](../app/api/frontend_api.py).

Incident lifecycle affects health through the linked alerts. Open and acknowledged alerts contribute to the asset's Warning or Critical state. Resolving an incident resolves its linked alerts and retires matching fault observations covered by those alerts. A newer fault event can make the asset Warning or Critical again. Explicit recovery events, such as `camera_online` or `link_up`, also clear the corresponding paired fault state. No data and never-reported assets remain visible as separate health conditions; resolving an incident does not manufacture telemetry or a heartbeat.

The system tiles and health chart are refreshed from `GET /dashboard/overview`; the equipment table is refreshed from `GET /dashboard/equipment-health`. The overall tile is Critical if any asset is Critical, Warning when warning/no-data/unknown assets remain, and Operational when assets are healthy. If every asset is unknown, the tile is Unknown. The status aggregation and chart rendering are implemented in [`app/api/frontend_api.py`](../app/api/frontend_api.py) and [`app/dashboard/static/dashboard.html`](../app/dashboard/static/dashboard.html).

### Incidents by asset chart

The **Incidents by asset** stacked bar chart groups incident records by each affected asset:

- **Green:** resolved incidents (kept as history).
- **Amber:** active Warning incidents (`open` or `acknowledged`).
- **Red:** active Critical incidents (`open` or `acknowledged`).
- **Gray:** active Info incidents.

An incident connected to more than one asset through its alerts appears against each affected asset. The chart uses incident lifecycle and severity, while the System health chart shows the asset's operational state. This means the charts can legitimately differ: a resolved incident can move from an active incident segment to the green Resolved segment, while the asset remains Warning if it still has a newer fault or stale data.

Incident bars are returned as `incident_bars` by `GET /dashboard/overview` and are grouped in [`app/api/frontend_api.py`](../app/api/frontend_api.py); the dashboard renders them in [`app/dashboard/static/dashboard.html`](../app/dashboard/static/dashboard.html). The incident chart shows all stored incident history and is filtered by the selected system; it is not limited to the selected telemetry time window.

### Trend charts

| Chart | What it counts or measures | Source |
|---|---|---|
| **Events by system** (stacked bars) | Non-heartbeat events grouped into time buckets by system. | `event_records` |
| **HVAC average temperature** (line) | Average temperature by bucket. | Temperature telemetry |
| **Network bandwidth utilization** (line) | Average and peak utilization by bucket. | Bandwidth telemetry |
| **Denied access attempts** (bars) | Denied attempts by bucket. The seed does not store granted attempts, so no fake zero series is drawn. | `event_records` |

The trend endpoint is `GET /dashboard/trends`. Its bucket size adapts to the selected time window, and it excludes routine heartbeats from event counts. These charts use the time-window filter; the incidents-by-asset chart reflects incident lifecycle history instead.

### Filters, Alert Center, and refresh behavior

- The top system filter redraws the health chart for the selected system and filters the trend and incident-chart data. System status tiles continue to show all five systems so they remain available as filters.
- The time filter changes the fact-data window used by trend and health calculations. “Now” is anchored to the latest stored observation, not the computer clock.
- The Alert Center displays unresolved alerts and filters by severity and system. Resolved alerts leave the active list; their history remains available through Incidents.
- Clicking **Open incident #…** on an alert loads that incident's details, evidence, and status controls.
- After an operator acknowledges or resolves an incident, the dashboard reloads incidents, the Alert Center, system health, and charts. Socket.IO broadcasts newly detected alerts to connected dashboards; lifecycle changes are refreshed by the page that performed the action.

The page is [`app/dashboard/static/dashboard.html`](../app/dashboard/static/dashboard.html), with Alert Center styles in [`app/dashboard/static/style.css`](../app/dashboard/static/style.css). Dashboard responses are implemented by [`app/api/frontend_api.py`](../app/api/frontend_api.py); Socket.IO and the startup and shutdown hooks are built in [`app/shell/app.py`](../app/shell/app.py).

### Why Alert Center and KPI counts can differ

The **Alert Center** lists detected alert records that are still open or acknowledged; resolved alerts are hidden from this active view. The **Alerts raised** and **Critical events** KPI cards (API keys `alerts_raised` and `critical_alerts`) count warning/critical (respectively critical) rows in `event_records` within the selected time window. They are device-event counts, not counts of Alert Center rows. The **Open critical alerts** KPI (`open_critical_alerts`) counts rows of the `alerts` table with severity critical and status open or acknowledged for the selected building and system, regardless of the selected time window (the same filter as the Alerts list). The **Open incidents** KPI counts incidents whose lifecycle is not resolved across the database, regardless of the selected time window or system. These definitions come from [`app/api/frontend_api.py`](../app/api/frontend_api.py) and [`app/boxes/db/impl/dashboard_core.py`](../app/boxes/db/impl/dashboard_core.py).

## Run locally with Docker Compose

### Requirements

- **Demonstrated team setup:** the demo stack and `qwen2.5:3b` were running on a team laptop with 8 GB RAM. A user-provided `docker stats` snapshot showed a 3.76 GiB Docker memory limit and about 968 MiB across API, database, freshness, and Ollama containers at that instant (Ollama about 829 MiB). This is an observed working configuration, not a cross-laptop guaranteed minimum or an inference peak measurement.
- **Recommended for smoother use:** 64-bit Intel/AMD laptop, 4 CPU cores, 16 GB RAM, and 30 GB free disk space. CPU-core count and disk target are planning guidance, not measured requirements.
- Docker Desktop for Windows lists 8 GB system RAM as a WSL 2 hardware requirement. The team run demonstrates that this project can run at 8 GB on at least one laptop; performance and headroom will vary by machine and concurrent workload.
- Windows 11 64-bit with hardware virtualization enabled, current WSL 2, Docker Desktop, and Compose v2. The one-command installer below is for Windows PowerShell. Docker's current requirements include a 64-bit SLAT-capable processor, virtualization, and WSL 2 version 2.1.5 or later ([Docker Desktop requirements](https://docs.docker.com/desktop/setup/install/windows-install/)).
- Internet access for the initial container-image and model downloads. Ollama lists `qwen2.5:3b` at about 1.9 GB; allow extra disk for images, build cache, and database growth ([Ollama Qwen2.5 model library](https://ollama.com/library/qwen2.5)).
- A local `.env` with a non-empty PostgreSQL password and machine-service token; the installer generates either when blank. The machine token is not a user login credential.
- The default host ports 5432 (PostgreSQL), 8000 (API), and 11434 (Ollama) must be available, or changed in `.env` before startup.

GPU acceleration is optional and is not configured by the current Compose file. Ollama can use the CPU, but response speed depends on the laptop. GPU behavior has not been verified for this project. Peak RAM during model generation and Qwen response latency on the demonstrated 8 GB laptop have not been measured.

### One-command Windows demo install

From a PowerShell window at the repository root, run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_demo.ps1
```

The installer creates `.env` from the example only when `.env` does not exist. It fills blank PostgreSQL and machine-service secrets with random values, starts the Compose project `anzma-demo` with the dashboard and freshness worker, waits for `/ready`, and waits for the configured Ollama model pull to finish. Compose runs all unapplied migrations through its one-shot `migrate` service before API startup. It preserves existing `.env` settings and volumes. If a required port is already occupied, set `DB_HOST_PORT`, `API_HOST_PORT`, or `OLLAMA_HOST_PORT` in `.env` and rerun. Create the first Administrator with `scripts/create_first_admin.py` and use `POST /auth/login` for backend user authentication; do not copy the machine-only `ANZMA_API_TOKEN` into the dashboard. Browser login in the static dashboard needs a separate frontend update. Keep `.env` private and out of source control.

For an isolated rehearsal, create a separate environment file with unused host ports and pass it with a unique Compose project name:

```powershell
$qaEnv = Join-Path $env:TEMP 'anzma-demo-qa.env'
$qaConfig = @('PGPASSWORD=', 'ANZMA_API_TOKEN=', 'DB_HOST_PORT=15441', 'API_HOST_PORT=18041', 'OLLAMA_HOST_PORT=11441', 'OLLAMA_MODEL=qwen2.5:3b')
[System.IO.File]::WriteAllLines($qaEnv, $qaConfig, [System.Text.UTF8Encoding]::new($false))
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_demo.ps1 -ProjectName anzma-demo-qa -EnvironmentFile $qaEnv
```

The installer generates the blank secrets. The separate project uses separate database and model volumes; remove only those explicitly named QA resources after reviewing the evidence. Do not reuse production or active-demo project names when validating a clean installation.

This installs the synthetic demo dataset. It does not configure or claim a live building data source. To inspect or stop the install, use project name `anzma-demo` and the Compose file shown in the commands above. Do not add `-v` to `down`; it removes database and downloaded model volumes.

### Start

From the repository root:

```bash
cp deploy/examples/.env.example .env
# Set PGPASSWORD and ANZMA_API_TOKEN with secure local values. Change host ports if needed.
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml up -d --build
```

Create the first Administrator after `/ready` reports ready:

```bash
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml exec api \
  python scripts/create_first_admin.py --email admin@example.com --display-name "Site Admin"
```

Use `POST /auth/login` with the Administrator credentials for backend user access. Sessions are opaque random database-backed tokens stored only as SHA-256 hashes; `ANZMA_SESSION_SECRET` is not used or required, and revoking session rows or disabling an account invalidates sessions. Production requires `ANZMA_ENVIRONMENT=production`, `ANZMA_AUTH_DISABLED=false`, and `ANZMA_COOKIE_SECURE=true` behind HTTPS. Login defaults to 30 requests/minute with burst 10; invitation and password-reset acceptance default to 10/minute with burst 5. Configure `ANZMA_LOGIN_RATE_LIMIT_PER_MIN`, `ANZMA_LOGIN_RATE_LIMIT_BURST`, `ANZMA_ACCOUNT_LINK_RATE_LIMIT_PER_MIN`, and `ANZMA_ACCOUNT_LINK_RATE_LIMIT_BURST` in `.env`. These limits are per IP and per process. The static dashboard still uses a legacy token prompt and needs a separate frontend update; do not paste `ANZMA_API_TOKEN` there. The machine token is limited to `POST /events` and `POST /alerts/run`, while ingestion uses per-source keys. Open [http://localhost:8000](http://localhost:8000) for the dashboard and [http://localhost:8000/docs](http://localhost:8000/docs) for the API. The explicit `--env-file .env` and `-p anzma-insight` ensure Compose reads the root configuration and targets the same project when you later rebuild a service.

Account invitation and password-reset links use the configured SMTP service. See [Account invitations and password resets](ACCOUNT_INVITATIONS.md) for `MAIL_*`/`FRONTEND_URL` settings and the restart command. The static dashboard has not yet added a forgot-password form; the backend request endpoint is `POST /auth/forgot-password`.

Check service and dependency readiness:

```bash
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml ps
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml exec -T db pg_isready -U postgres -d anzma
curl -i http://localhost:8000/health
curl -i http://localhost:8000/ready
```

Expected bodies are `{"status":"ok"}` from `/health` and `{"status":"ready","database":"up"}` from `/ready`. `/health`, `/ready`, and static dashboard files are public. User data/control REST routes and Socket.IO require a user session with RBAC; the machine bearer is not user authentication. The port variables in `.env` change host ports while container ports remain fixed.

To rebuild only the API after changing application or dashboard files:

```bash
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml up -d --build api
```

The PostgreSQL initialization scripts run only when the database volume is empty. Existing volumes are not reseeded automatically; the same one-shot migration runner applies every unapplied migration from 006 onward before API startup. For an existing customer database, back up first and run the runner through that customer's Compose API service as described in [`DATA_MIGRATION_PLAN.md`](DATA_MIGRATION_PLAN.md). The freshness evaluator is opt-in and runs when Compose is started with the `freshness` profile. Avoid `down -v` for routine restarts: it deletes the local PostgreSQL data and downloaded Ollama models. Compose binds PostgreSQL and Ollama to loopback by default; external publication requires an explicit bind-address override and network controls. Compose services and initialization mounts are defined in [`deploy/compose/docker-compose.yml`](../deploy/compose/docker-compose.yml).

If Ollama or its model is unavailable, database-backed dashboard features continue to work and explanations can use the deterministic fallback. The AI runtime is optional for normal dashboard operation.

## Main API endpoints

| Endpoint | Purpose |
|---|---|
| `GET /dashboard/overview` | System status, KPIs, and incident-chart data. Accepts `hours` and `system_type`. |
| `GET /dashboard/trends` | Event and telemetry time series. Accepts `hours` and `system_type`. |
| `GET /dashboard/equipment-health` | Per-asset status and last-seen information. |
| `GET /alerts` | Alert Center records, including status and linked incident ID. |
| `GET /incidents` | Ranked incidents and their linked alert IDs. |
| `GET /incidents/{id}` | Incident details and recommended actions. |
| `POST /incidents/{id}/status` | Acknowledge or resolve an incident and its linked alerts. |
| `GET /incidents/{id}/evidence` | Re-verified evidence for the incident. |
| `POST /alerts/{id}/explain` | Evidence-grounded explanation, with optional local model use. |
| `POST /api/v1/ingest/batches` | Authenticated, versioned batch ingestion for telemetry, events, and equipment state. |
| `GET /api/v1/ingest/batches/{batch_id}` | Retrieve batch outcomes and full rejected-record audit for the authenticated source. |

The v1 ingestion contract, response semantics, API-key lifecycle, and provisioning steps are in [`INGESTION_CONTRACT.md`](INGESTION_CONTRACT.md). Existing `POST /events` and `POST /alerts` routes remain supported.

## Configuration

All settings come from environment variables (names listed in [`deploy/examples/.env.example`](../deploy/examples/.env.example)). Only the Config box, [`app/boxes/config/`](../app/boxes/config/), reads them: `load_settings(environ)` in `api.py` returns one frozen `Settings` object (sections `db`, `model`, `auth`, `login`, `rate_limit`, `cors`, `freshness`, `loops`, `chat`, `analytics`, `connectors`). Pass a dict as `environ` in tests; `None` reads the process environment. Secrets (`PGPASSWORD`, `ANZMA_API_TOKEN`, connector key) never appear in `repr`. Mail settings are validated when a message is sent (`MailSettings.from_env`), so the app starts without SMTP. New settings: add them to `impl/settings.py` and to the defaults test `tests/unit/test_config_settings.py`; do not call `os.getenv` elsewhere (the import guard fails).

- **`.env` cannot turn authentication off.** `ANZMA_AUTH_DISABLED` in a `.env` file is ignored (a warning is logged); set it only in the real process environment, and only together with `ANZMA_ENVIRONMENT=local`.
- **Whenever authentication is off the app logs `SECURITY WARNING: authentication and role checks are OFF ...` at startup.**
- **The security check runs when `app.main` is imported**, so a forbidden combination (auth off outside `local`, production without secure cookies or a 32-character `ANZMA_API_TOKEN`) stops the app and any script or test that imports it.

## Repository map

| Path | Responsibility |
|---|---|
| [`app/boxes/config/`](../app/boxes/config/) | Config box: the only code that reads environment variables or `.env` (see Configuration below). |
| [`app/boxes/db/`](../app/boxes/db/) | DB box: the only code under `app/` that imports `psycopg` / `psycopg2`, opens connections and holds SQL. |
| [`app/main.py`](../app/main.py) and [`app/shell/`](../app/shell/) | `main.py` is wiring only (12 lines); `app/shell/app.py` builds the FastAPI app, middleware, routers, Socket.IO live alerts and startup hooks; `container.py` builds the boxes. |
| [`app/api/`](../app/api/) | Thin HTTP routers (the edge); they call the boxes and hold no SQL. |
| [`app/boxes/`](../app/boxes/) | The nine boxes, each `api.py` (contract), `errors.py`, `impl/`: config, db, identity, model, ingestion, analytics, alerts, chat, dashboards. |
| [`app/api/frontend_api.py`](../app/api/frontend_api.py) | Dashboard, alert, trend, incident-chart, and equipment-health API responses. |
| [`app/boxes/alerts/`](../app/boxes/alerts/) | Alert rules, thresholds, and detection behavior. |
| [`app/boxes/alerts/impl/incident_engine.py`](../app/boxes/alerts/impl/incident_engine.py) | Alert grouping, incident lifecycle, and status propagation. |
| [`app/boxes/db/impl/dashboard_core.py`](../app/boxes/db/impl/dashboard_core.py) | Shared asset-health and KPI calculations (inside the DB box). |
| [`app/dashboard/static/`](../app/dashboard/static/) | Dashboard HTML, CSS, JavaScript, and bundled chart library. |
| [`app/boxes/db/impl/`](../app/boxes/db/impl/) | DB box implementation: connections, stored reads and idempotent alert storage (`alert_rows.py`, `stored_reads.py`, `connection.py`). |
| [`db/init/`](../db/init/) and [`db/migrations/`](../db/migrations/) | Initial schema, synthetic data, and schema changes. |
| [`tests/`](../tests/) | Unit, integration, and scenario checks. |
| [`deploy/compose/`](../deploy/compose/) | Docker image and Compose services. |
| [`docs/`](../docs/) | Run guide, data model, architecture, and project history. |
| [`PERMISSION_COVERAGE.md`](PERMISSION_COVERAGE.md) | Current REST and Socket.IO permission/operation inventory, including gaps in permission descriptions. |
| [`AUTH_OPTIONS.md`](AUTH_OPTIONS.md) | Human decision note comparing source and operator authentication options. |
| [`TLS_REVERSE_PROXY.md`](TLS_REVERSE_PROXY.md) | Operator guide and untested Caddy/nginx TLS proxy examples. |
| [`BACKUP.md`](BACKUP.md) | Scheduled PostgreSQL backup creation, retention, and verification status. |
| [`RESTORE_RUNBOOK.md`](RESTORE_RUNBOOK.md) | Scratch restore verification and incident cutover/rollback procedure. |
| [`SIMULATOR_DESIGN.md`](SIMULATOR_DESIGN.md) | Human decision note for the proposed reference simulator connector. |
| [`FRESHNESS_DESIGN.md`](FRESHNESS_DESIGN.md) | Human decision note for reporting freshness, source liveness, data gaps, and building schedules. |
| [`ACCOUNT_INVITATIONS.md`](ACCOUNT_INVITATIONS.md) | Local-user invitations, one-time account tokens, and administrator-issued password resets. |
| [`ADMIN_API.md`](ADMIN_API.md) | Role, user, scope, permission-catalogue, and audit administration endpoints. |

## Product direction and architecture

The CEO-confirmed product references are preserved in [`product_reference/`](product_reference/README.md). The executive review starting point is [`CEO_ARCHITECTURE_REVIEW_BRIEF.md`](CEO_ARCHITECTURE_REVIEW_BRIEF.md). The project north star is [`PROJECT_CHARTER.md`](PROJECT_CHARTER.md); the proposed end-to-end solution is [`WHOLE_SOLUTION_ARCHITECTURE.md`](WHOLE_SOLUTION_ARCHITECTURE.md); and [`PRODUCT_REQUIREMENTS_TRACEABILITY.md`](PRODUCT_REQUIREMENTS_TRACEABILITY.md) distinguishes current code evidence from future requirements. The [delivery roadmap](DELIVERY_ROADMAP.md) separates CEO customer gates from engineering increments, and [`G0_REPOSITORY_BASELINE.md`](G0_REPOSITORY_BASELINE.md) records the current source/worktree status. Pilot outcomes and attribution are defined in [`BUSINESS_OUTCOMES_AND_SUCCESS_MEASURES.md`](BUSINESS_OUTCOMES_AND_SUCCESS_MEASURES.md). The [static review of the uncommitted G1 slice](v02/G1_STATIC_REVIEW.md) records code-level findings without claiming fresh test evidence. The target documents describe intended capabilities and must not be read as proof that the current simulated-data demo already delivers them. Open business and technical choices are tracked in [`ARCHITECTURE_DECISION_REGISTER.md`](ARCHITECTURE_DECISION_REGISTER.md); analytic prerequisites and status are in [`ANALYTICS_CAPABILITY_CATALOG.md`](ANALYTICS_CAPABILITY_CATALOG.md); and the pilot source/device intake is in [`PILOT_SYSTEM_QUALIFICATION_TEMPLATE.md`](PILOT_SYSTEM_QUALIFICATION_TEMPLATE.md).

## Project status and limitations

- The default dataset is synthetic and is loaded only when PostgreSQL initializes an empty volume.
- User-facing APIs and Socket.IO use per-user database-backed sessions and RBAC. The shared `ANZMA_API_TOKEN` is accepted only on `POST /events` and `POST /alerts/run`; ingestion has separate source-scoped keys. The static dashboard login has not yet been migrated to user sessions. The demo does not directly connect to building devices.
- Incident resolution is an operator workflow state; linked alert records and covered fault observations are updated, but missing/stale data can still leave the asset in Warning.
- Recommendations are advisory. The application does not execute actions on HVAC, networking, access, CCTV, or fire-alarm equipment.
- Historical verification notes in `docs/` describe their recorded runs; they are not evidence that the current workspace or container has just been tested.
