# Universal Connector Platform: Phase 4 status (generic connector runtime)

Local record, nothing staged or committed. Branch `main`, HEAD `f59818e` (2026-12-14). Offline only: no Docker, no database, no live
EBO request, nothing sent to a real Core.

## Status

| Item | Status |
|---|---|
| Implementation | **DONE, offline** |
| `tests/unit` + `tests/contract` | **PASSED**: 2025 passed, 1 skipped, 523 subtests (Phase 3: 1948 passed; +77 new). Skip = `test_simulator.py:202`, needs a disposable Core + PostgreSQL |
| New Phase 4 tests alone | **PASSED**: 77 (23 registry/config, 26 lifecycle/scheduler, 10 offline integration, 18 contract) |
| Golden baseline (`test_connector_baseline.py`) | **PASSED** inside the full run |
| Docker image builds, DB integration tests, live EBO, real Core | **NOT RUN** (forbidden this phase) |
| Phase 4 acceptance | **ACCEPTED by the owner on 2026-12-14**, on offline evidence only. Open items stay open: legacy Core importer (O3), reference-only runner service, no runtime control surface, Docker/DB/live checks not run |

## Architecture: Adapters -> runtime -> Core APIs

New package `connectors/runtime/` (imports nothing from `app/`; no adapter named except `builtin.py`):

| Module | Role |
|---|---|
| `registry.py` | `AdapterRegistration` (SDK manifest + descriptor, `build`, optional `build_sync`, `optional_settings`, `validate_settings`) and `ConnectorRegistry` (explicit `register`, `get`, `describe`). Refuses: descriptor/manifest mismatch, non-read-only, credential-looking optional settings, duplicates. `from_files()` loads `manifest.json` + `descriptor.json` |
| `config.py` | `InstanceConfig` (id, adapter, non-secret `settings`, `secret_refs`, interval, failure bound), `validate_instance_config` against the descriptor, `SecretStore` (`InMemorySecretStore`, `EnvSecretStore`). A secret value in `settings` is refused; secrets resolve only at initialisation |
| `lifecycle.py` | `Instance`: CONFIGURED -> INITIALIZED -> RUNNING -> STOPPED / FAILED. initialize, test_connection, start (proves the connection first), stop (cancellation flag, waits for the run, closes), reset, health. Failure policy below |
| `scheduler.py` | `Scheduler`: deterministic `tick(now)`, bounded worker pool, optional background thread. Overlap prevented by the atomic `Instance.claim` |
| `core_sink.py` | `HttpCoreSink`: the only route to Core, `POST /api/v1/ingest/batches`, bearer key, refuses any batch not claiming contract 1.0, no redirects, no env proxies, HTTPS outside loopback, bounded response |
| `engine.py` | `RuntimeEngine`: add/remove instance, test, start, stop, reset, health, status, tick, shutdown, identical for every adapter |
| `builtin.py` | The one place that names the shipped adapters (`default_registry()`) |

Adapter side (registration only, no runtime change): `connectors/reference_rest/registration.py`, `connectors/ebo_ews/registration.py`.

- Reference REST: monitored by default; setting `source_code` + `building_code` + `state_path` turns on scheduled sync through the existing `run_checkpointed_sync` (durable outbox/checkpoint, same batch id on resend). Window: resumes an interrupted range, else continues from the last COMPLETE `to_utc`, else `now - lookback_seconds`. Peer check blocks link-local/metadata/unspecified/multicast addresses.
- EBO EWS: monitored only (connection test and `GetWebServiceInformation` health); declares no sync because no live operational read path exists. Tests use a stub client.

Failure policy: non-retryable category (authentication, authorization, protocol, invalid source data, Core rejection, configuration, unclassified) opens the circuit at once (FAILED, nothing scheduled, operator `reset`). Retryable (connection, timeout, rate limited) retries with `engine.retry.backoff_seconds`, capped by the interval, up to `max_consecutive_failures`. Errors are stored as category + redacted message.

## Files changed

New: `connectors/runtime/{__init__,registry,config,lifecycle,scheduler,core_sink,engine,builtin}.py`,
`connectors/reference_rest/registration.py`, `connectors/ebo_ews/registration.py`, `tests/fixtures/runtime_stubs.py`,
`tests/unit/test_runtime_registry_config.py`, `tests/unit/test_runtime_lifecycle_scheduler.py`,
`tests/unit/test_runtime_integration_offline.py`, `tests/contract/runtime/test_runtime_contract.py`, this record.
No existing file was edited. Core ingestion 1.0, the SDK, the engine, manifests, descriptors, `connectors/runner/service.py` and `app/` are untouched.

## Limitations and unverified

1. **Core still contains one adapter import.** `app/api/connector_management_api.py` imports `connectors.reference_rest` and runs sync inside Core. It is not wired into the app (contract test enforces that, and that no other `app/` file imports `connectors`) and is already allowlisted as decision O3. I did not delete or rewrite it: that needs your decision. Until it is removed, "Core never imports adapters" is true of the running app but not of the repository.
2. **`connectors/runner/service.py` (the Core-facing `/v1/test-connection` probe) is still reference-only.** Preserved byte-for-byte for backward compatibility; it does not dispatch through the registry. Moving it onto the runtime needs a probe hook plus the SSRF origin allow-list, and is a separate step.
3. **No HTTP control surface for the runtime yet.** It is a library/engine; no authenticated API starts or stops instances, and nothing launches it as a process or container (no Dockerfile/compose change; images not rebuilt or tested).
4. **Instance registry is in memory.** Configuration is supplied by the caller on start; instance definitions are not persisted. Only the Reference REST adapter's own checkpoint is durable. Runtime counters reset on restart.
5. **Reference REST `test_connection` reports every failure as `CONNECTION_FAILED`** (401 included; pinned by existing tests and left alone), so at start the runtime cannot tell a bad credential from an outage. Scheduled sync errors do carry real categories.
6. **A running job cannot be killed**, only asked to stop (`ctx.cancelled`). A hung adapter call keeps its worker until its own timeout.
7. **EBO and live behaviour:** nothing here proves EBO against a real controller, and EBO has no scheduled data path. Real Core, PostgreSQL ingestion, Docker builds: not run.
8. `graphify update .` not run (rewrites tracked graph files; left to you, as in earlier phases).
