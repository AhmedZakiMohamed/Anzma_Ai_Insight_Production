# Anzma AI Insight Core — Deployment Standard

**Status:** Local Docker Compose deployment verified on 19 November 2026; customer production deployment remains unverified
**Scope:** Repeatable Core installation without customer-specific source-code changes

## 1. Deployment goals

- Install the same Core application in different customer environments.
- Supply environment-specific values externally.
- Keep secrets out of source, images, and logs.
- Initialize and upgrade the database through controlled migrations.
- Preserve database data across container restart/replacement.
- Distinguish process liveness from dependency readiness.
- Keep evidence retrieval and deterministic behavior available when the model is unavailable.
- Provide installation, upgrade, backup, and troubleshooting instructions.

## 2. Proposed deployment components

```text
Docker Compose
  - Core API and dashboard
  - PostgreSQL with persistent storage
  - Optional freshness evaluator profile (database-only service)
  - Optional Ollama service or externally managed local Ollama endpoint
```

This is a proposal, not verified deployment behavior. Docker execution was unavailable during the baseline review.

## 3. Configuration contract

The reviewed application reads `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `CHAT_USE_LLM`, `DETECT_INTERVAL`, `ALERT_POLL_INTERVAL`, `OLLAMA_HOST`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT`, and `ANZMA_DRIVER`.

| Group | Settings | Requirements |
|---|---|---|
| Database | `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | Password supplied as a secret; host/port are deployment-specific |
| AI provider | `CHAT_USE_LLM`, `OLLAMA_HOST`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT` | Model may be disabled; outage must not disable deterministic fallback |
| Runtime | `DETECT_INTERVAL`, `ALERT_POLL_INTERVAL`, log level | Validate values and bounds at startup |
| API security | Per-user login/session and RBAC for user data; `ANZMA_API_TOKEN` only for `POST /events` and `POST /alerts/run`; per-source keys for ingestion | Use HTTPS and `ANZMA_COOKIE_SECURE=true`; configure a unique service token, per-user roles/scopes, and production mode |
| Account links | `ANZMA_INVITATION_TOKEN_HOURS` (72; 1–720), `ANZMA_PASSWORD_RESET_TOKEN_MINUTES` (30; 1–1440) | Invitation and password-reset expiry. Invite/reset tokens are one-use and only SHA-256 hashes are persisted. |
| Account email | `MAIL_PROVIDER`, `MAIL_HOST`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_SECURITY`, `MAIL_FROM_EMAIL`, `MAIL_FROM_NAME`, `MAIL_TIMEOUT_SECONDS`, `FRONTEND_URL`, `INVITATION_ACCEPT_PATH`, `PASSWORD_RESET_PATH` | SMTP STARTTLS or implicit TLS with certificate verification. Settings may be empty in development; delivery fails clearly until configured. Supply credentials through protected environment/secrets, never Git. Production links require a public HTTPS origin. |
| Ingestion rate limit | `ANZMA_INGEST_RATE_LIMIT_PER_MIN` (60) and `ANZMA_INGEST_RATE_LIMIT_BURST` (10) | Per credential, in-memory per API process; invalid or nonpositive values fall back to defaults with a warning |
| Cross-origin browser access | `ANZMA_CORS_ALLOWED_ORIGINS` | Empty by default (same-origin only); configure comma-separated exact `http://` or `https://` origins for both REST and Socket.IO. Wildcards and invalid entries are ignored with a warning. |
| Freshness evaluator | `ANZMA_FRESHNESS_INTERVAL_SECONDS` (60), `ANZMA_FRESHNESS_LOCK_RETRY_SECONDS` (5) | Opt-in Compose profile; one PostgreSQL session advisory lock per database. Invalid or nonpositive values use the defaults with a warning. |
| Source liveness | `ANZMA_SOURCE_SILENCE_MULTIPLIER` (3), `ANZMA_MASS_STALE_MIN_SERIES` (3), `ANZMA_MASS_STALE_PERCENT` (50) | Passed to the evaluator service and used only for evidence/classification; silence never creates OFFLINE or alerts. |

Other application settings still need per-module verification; each deployed setting should have one documented source and bound checks. Email settings are validated when a send is attempted, so missing SMTP configuration does not prevent development/test startup.

## 4. Secrets handling

- Keep real `.env` files out of version control; provide placeholders only in `.env.example`.
- The repository example is `deploy/examples/.env.example`. For mail, obtain a verified sender, SMTP relay details and any required authentication from IT; place them in a protected deployment environment file or secret manager. Do not send mail passwords or API credentials in chat or commit them.
- Never put credentials in Dockerfiles, source, images, logs, or example commands.
- Use a protected local environment file for development and the deployment platform's secret mechanism for customer installs.
- Rotate credentials through deployment configuration, not source edits.
- **Credential audit log:** `scripts/ingestion_admin.py` emits one JSON line to stderr after each committed key creation, rotation, or revocation. Example: `{"timestamp":"2026-11-19T14:30:00Z","event":"KEY_ROTATED","source_code":"ahu-east","key_prefix":"a1b2c3d4e5f6","credential_id":42,"actor":"operator","outcome":"SUCCESS","host":"api-host"}`. Capture the CLI process stderr with the operator/central log collector; for a local Docker exec, append stderr only to a protected audit file (`2>>/secure/path/credential-audit.jsonl`). Do not capture stdout, because the existing CLI prints the one-time key there. Audit records contain no key or hash.
- Do not expose PostgreSQL or Ollama ports outside the intended network without an explicit deployment decision.

## 5. Database initialization and migrations

- Confirm the canonical schema/migration authority with Ahmed.
- Use versioned migrations and record applied versions.
- Make migrations repeatable and fail clearly when they cannot complete.
- Separate schema migration from optional seed/demo data where practical.
- Back up persistent data before upgrades.
- Use one canonical migration source for deployment and tests.
- Verify both clean installation and supported upgrade paths.

The current working tree has one bootstrap schema at `db/init/anzma_schema.sql` (a client install loads no demo data; the demo seed `anzma_demo_seed.sql` is opt-in through `docker-compose.demo-seed.yml`); Compose and test bootstraps use versioned migrations from `db/migrations/`. See `DATABASE_BASELINE.md` for the sequence. Do not restore or add a second runtime schema copy.

## 6. Startup, liveness, and readiness

- Validate required configuration at startup; errors must not reveal secret values.
- Liveness reports whether the process runs. Readiness reports whether dependencies required for advertised behavior are available.
- `/health` returns `{"status":"ok"}` for process liveness; `/ready` returns `{"status":"ready","database":"up"}` only while PostgreSQL answers `SELECT 1`.
- Compose startup order alone does not prove PostgreSQL readiness. Use a readiness check and bounded retry.
- If Ollama is optional, report model unavailability separately and preserve deterministic fallback.
- API process health does not prove sensor data is current or equipment is healthy.

## 7. Persistent storage and restart behavior

- Store PostgreSQL data in a named persistent volume or managed persistent location.
- Replacing/restarting the application container must not erase operational history.
- The freshness evaluator is a separate opt-in Compose service. It waits for PostgreSQL, holds a session advisory lock for its lifetime, and restarts after a failed pass. SIGTERM/SIGINT finish the active pass and release the lock. It does not need the API or Ollama service.
- Start it with `docker compose --profile freshness up -d db freshness`; inspect output with `docker compose --profile freshness logs -f freshness`; stop it with `docker compose --profile freshness stop freshness`. The interval defaults to 60 seconds. Verify `FRESHNESS_PASS` log lines and monitor `evaluated_at`/snapshot age through the operator API; `FRESHNESS_PASS_FAILED` means that pass exited unsuccessfully and Compose will restart the process.
- Keep application containers stateless unless a documented feature requires local state.
- Decide whether included Ollama model files use persistent storage.
- Document and verify backup/restore before commercial release.
- Define log storage and retention expectations.

## 8. Local AI model configuration

- Select models through configuration and the provider interface.
- Document the model name and provisioning procedure.
- Make model download an explicit setup step if not already installed.
- Model timeout/outage must not block evidence retrieval or deterministic fallback.
- Integrated Ollama/Qwen success remains outstanding until a request through the application succeeds.
- Measure performance on target deployment hardware; do not infer it from the development laptop.

## 9. Verified local installation sequence

The exact historical clean-clone run and first batch evidence are in [`DAY3_DEPLOYMENT_VERIFICATION.md`](DAY3_DEPLOYMENT_VERIFICATION.md); it predates the migration-runner service and per-user browser login. On a current checkout, Compose initializes an empty database through migration 012, then the `migrate` one-shot service runs `scripts/apply_migrations.py` and must complete successfully before the API or freshness worker starts. The runner discovers every unapplied migration file from 006 onward, including both 014 files in filename order, and records each full migration stem. Existing volumes are upgraded by the same runner after backup review. Create the first Administrator with `scripts/create_first_admin.py`, then sign in through `POST /auth/login`; do not use `ANZMA_API_TOKEN` as a browser credential. See README for commands. PostgreSQL/Ollama bind to loopback by default.

## 10. Troubleshooting guide

| Symptom | Checks |
|---|---|
| Core fails during startup | Configuration validation and required settings; do not print secrets |
| Database connection fails | PostgreSQL status, service hostname, port, credentials, readiness |
| Dashboard has no operational data | API responses, DB contents, filters/time range, data availability |
| Readings are stale or absent | Source path, timestamps, identity mapping, and quality state |
| Assistant uses fallback | `CHAT_USE_LLM`, Ollama reachability, model name, timeout, model availability |
| Alerts do not appear | Input data, detector execution, configured rules, logs |
| Data disappears after restart | Persistent volume and backup/restore configuration |

## 11. Release verification gates

Do not mark deployment verified until actual results show: clean installation; configuration without source edits; safe secrets handling; fresh and upgrade migrations; data persistence across restart; clear invalid-configuration failure; distinct liveness/readiness behavior; accurate database-unavailable behavior; integrated Ollama/Qwen success; documented model outage fallback; and useful troubleshooting without secret exposure.
