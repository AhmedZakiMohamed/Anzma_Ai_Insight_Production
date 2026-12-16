# Phase 7, P7-1 Runtime service: status

Updated 2026-12-14. **ACCEPTED by the owner on 2026-12-14 AS OFFLINE-VERIFIED** (simulator and loopback evidence only; the 'Not done, not verified' list below stays open and is not closed by this acceptance). Implementer decisions 1 to 7 below were not individually confirmed by the owner; they stand as implemented until the owner says otherwise. P7-2 is in planning (`phase7-p72-plan.md`); P7-3 to P7-7 are not started. Phase 7 is not complete; the platform is NOT declared production-ready.
Authorized by the owner as "P7-1 only", under decisions D1 to D5 recorded in `phase7-plan.md` section 5a.

## What exists now
`python -m connectors.runtime` runs the connector runtime as a process. New files in `connectors/runtime/`: `service.py` (startup, shutdown, environment, wiring), `instance_files.py` (D1), `state_store.py` (D2), `secret_files.py` (D3), `operator_api.py`, `__main__.py`.
One small addition to `lifecycle.py`: `Instance.persistable()` and `Instance.restore()` (local state bookkeeping only; no source is contacted). No change to the SDK, engine, Core, ingestion contract 1.0, the adapters, or the existing registry/scheduler/sink.

## How it behaves
**Startup order:** take the single-writer state lock -> read saved state -> load instance files -> validate and add each instance -> restore its saved state if the configuration digest still matches -> serve the operator surface -> start every instance that is not restored with an open circuit -> run the scheduler.
A bad instance file, an instance that cannot initialise, or one whose source is down never stops the others. An unapproved Site Mapping stops that instance at initialisation, before any source is contacted (tested with the real MQTT adapter).
Instances start one after another: a slow source delays the ones after it by at most its own connection timeout.

**Shutdown (SIGTERM or SIGINT):** stop the operator surface, stop scheduling and ask every running job to wind down, wait for runs in flight within ANZMA_RUNTIME_SHUTDOWN_SECONDS (shared budget), write final state, release the lock. Exit code 0 = clean, 1 = a run was still in flight at the budget (the process then exits immediately), 2 = could not start.

### Instance files (D1)
One file per instance in `ANZMA_RUNTIME_CONFIG_DIR`, named `<instance_id>.json`, read once at startup (restart to change). Unknown fields are refused. Secrets are references only.
```json
{"format": "anzma-instance/1", "instance_id": "site-a-mqtt", "adapter_id": "anzma.mqtt",
 "settings": {"broker": "broker.internal:8883", "username": "anzma", "mapping_path": "/etc/anzma/mappings/site-a.json"},
 "secret_refs": {"password": "site-a-mqtt-password"},
 "interval_seconds": 300, "max_consecutive_failures": 5}
```
`interval_seconds` (default 300) and `max_consecutive_failures` (default 5) are optional. Hidden files and non-`.json` files are ignored; a file over 64 KiB is refused.

### Service environment
| Variable | Default | Meaning |
|---|---|---|
| ANZMA_RUNTIME_CONFIG_DIR | required | instance files |
| ANZMA_RUNTIME_STATE_DIR | required | state directory (writable, persistent) |
| ANZMA_CORE_URL | required | Core base URL (HTTPS outside loopback) |
| ANZMA_SECRETS_MODE | `files` | `files` (production) or `env` (development and tests; logs a warning) |
| ANZMA_SECRETS_DIR | required in `files` mode | one file per secret reference |
| ANZMA_CORE_API_KEY_REF | `core_api_key` | reference of the Core ingestion key, resolved through the same secret store |
| ANZMA_OPERATOR_TOKEN_REF | `operator_token` | reference of the operator bearer token (ASCII, at least 32 characters) |
| ANZMA_RUNTIME_BIND / _PORT | `127.0.0.1` / `18113` | operator surface address; use the internal-network address only, never publish it |
| ANZMA_RUNTIME_MAX_WORKERS | 4 | concurrent runs (1 to 64) |
| ANZMA_RUNTIME_SHUTDOWN_SECONDS | 30 | graceful shutdown budget (1 to 600) |

### Persisted state (D2)
`state.json` in the state directory: per instance only `config_digest`, `circuit_open`, `consecutive_failures`, `last_success_at`, `last_error_category`. Atomic writes (temp file, fsync, rename), mode 0600; directory 0700. Written within about one second of a change by a background saver, immediately after every operator action, and at shutdown (a crash can lose at most about a second of change).
`runtime.lock` is held for the life of the process: a second runtime on the same directory refuses to start with exit code 2 (one runtime per site, same host; it is not a cross-host guard).
A saved state applies only while the instance file's digest is unchanged; otherwise it is discarded and logged. An open circuit stays open across a restart and the instance is NOT started, so a crash loop cannot keep sending a rejected login; the operator uses `reset` (then `start`).
An unreadable or invalid state file is a clean start with a WARNING in the log and in `service.state_warning`; the bad file is kept as `state.json.corrupt`.

### Secret files (D3), permissions, ownership, rotation
- One file per reference, name = reference. Only plain references are accepted: letters, digits, `_ . -`, starting with a letter or digit, no `..`, at most 128 characters. A slash, colon, leading dot or `..` is refused, and the resolved path must stay inside the secrets directory (symlinks inside the directory, as mounts use, work; links leaving it are refused). The file content is the value; one trailing newline is removed; at most 8 KiB; empty is refused.
- Recommended: directory owned by the account the runtime runs as, mode 0700; files mode 0400 (or 0440 with a dedicated group); a memory-backed mount where available. The runtime image runs as a non-root user, so the mount must be readable by that user. Group- or world-readable files are accepted but logged once as a warning (some mounts force 0644).
- **Rotation (VERIFIED by test):** a secret is read when an instance is initialised. `stop` then `start` does NOT re-read it (the built connector is kept). Rotate with: replace the file, then `stop`, `reset`, `start` for that instance (or restart the service). The Core API key and operator token are read once at service start: rotate by replacing the file and restarting the service.

### Operator surface (internal network)
Bearer token required on everything except `GET /livez` (bare liveness, no data). Plain HTTP: private network only, or terminate TLS in front (transport protection is P7-2).
| Request | Result |
|---|---|
| `GET /v1/instances` | one snapshot: `service` (phase, started_at, instances_loaded, state_warning, config_errors) and `instances` |
| `GET /v1/instances/<id>` | one instance |
| `POST /v1/instances/<id>/start`, `/stop`, `/reset`, `/test-connection` | the instance after the action (`stop` adds `stopped`, `test-connection` adds `result`) |
Errors: 401 bad token, 404 unknown instance or path, 405 other methods, 409 conflict or instance not ready, 413 body over 1 KiB, 502 connection test failed, 500 other (type only, no detail). There is no write verb and no route that reaches a vendor system except the read-only connection test.
**Snapshot content (D4):** the same structure P7-3 must derive the Prometheus text from. It carries no credentials, hosts, settings, point ids or payloads, and `last_error` is `{category, at}` only (the lifecycle still keeps its redacted message in memory; it is not exposed).

## Conformance to the approved decisions
| Decision | Implemented | Evidence |
|---|---|---|
| D1 file-based, one versioned JSON per instance, startup only, bad file does not block others, service settings from env, secrets as references | yes | `test_runtime_instance_files.py` (22), service tests |
| D2 minimal state, digest-bound, atomic, single-writer lock, five fields only, no secrets/payloads/error text, one runtime per site, corrupt = clean start + warning | yes | `test_runtime_state_store.py` (22), `test_runtime_service.py` (20), process tests |
| D3 mounted secret files, env kept for dev/tests, Core key through the same store, no path traversal, documented permissions/ownership/rotation, no vault, no dependency | yes (documentation above) | `test_runtime_secret_files.py` (25), wiring test records the references resolved |
| D4 (the part belonging to P7-1: the status snapshot shape, internal and protected surface) | snapshot and surface only; the Prometheus text itself is P7-3 and is NOT implemented | `test_runtime_operator_api.py` (10) |
| D5 | no history/event delivery introduced; nothing changed in delivery or contract 1.0 | none needed |

## Decisions the implementer made inside the approval (owner may change any)
1. The operator status omits the stored error message (category and time only), reading D4's "never expose raw error messages" literally for the JSON snapshot too. Cost: an operator sees the category, not the text; diagnostics belong to redacted structured logs (P7-3).
2. Circuits that opened for category CONFIGURATION (for example a missing secret file or an unapproved mapping) are persisted like any other circuit, as D2 says. After the operator fixes the secret or the mapping, a service restart alone keeps the instance FAILED; `reset` is needed. A refinement (not persisting CONFIGURATION circuits, since no source was contacted) is available if you prefer.
3. `GET /livez` is unauthenticated and carries no data (needed by an orchestrator health check).
4. The file name must equal the instance id (`<instance_id>.json`), so ids cannot clash across files.
5. In `files` mode a reference with a slash or colon cannot resolve (the instance then fails initialisation with category CONFIGURATION). The environment mode is allowed with a warning, not refused.
6. Saved state for an instance whose file currently fails to load is dropped (only loaded instances are saved).
7. The existing contract test that allowlists public runtime verbs (`test_no_runtime_public_operation_is_a_write_or_control_verb`) was extended with exactly `persistable` and `restore`.

## Evidence (offline; Python 3.11.9, pytest 9.2.0)
- 106 new tests: instance files 22, state store 22, secret files 25, service 20, operator API 10, real-process end to end 7. Repeated 3 times, stable.
- Full `tests/unit tests/contract`: **2381 passed, 1 skipped** (the previous 2275 plus 106). Existing runtime contract tests (no adapter named in the runtime, no dynamic loading, no write verbs) pass.
- Mutation checks (temporary, each reverted and the files verified identical to the pre-mutation copies): saved state never restored, digest binding removed, state holding error text, operator view exposing the raw message, secret references allowing a slash, containment check removed, single-writer lock removed, operator auth bypass, corrupt state made fatal, shutdown ignoring runs in flight, and one bad instance file blocking all. Each makes at least one test fail (1 to 18). A first attempt ran no tests because of a shell quirk and was discarded.
- End-to-end test (real `python -m connectors.runtime` process): MQTT simulator on loopback, approved synthetic mapping, fake Core on loopback. It checks delivery to the fake Core with the Core key read from a mounted secret file, the operator surface, SIGTERM exit code 0 with final state written and the lock released, a refused second process (exit 2) while the first keeps running, a restart that resumes delivery, and exit 2 without a traceback for missing settings or a missing Core key. The process output contains none of the secret values.

## Not done, not verified
- No TLS on the operator surface and no authentication beyond one bearer token (P7-2). No rate limiting or lockout on token guesses.
- No metrics endpoint (P7-3), no structured-log work, no alert rules.
- Not in any Docker image, no Compose service, no healthcheck definition (P7-5). The runner image is unchanged.
- No CI (P7-6). No soak test, no restart-storm or staggered-start work (P7-4).
- Real Core and PostgreSQL, a real broker, EBO and BACnet devices were not used (P7-7). All end-to-end evidence is simulator/loopback.
- POSIX only (`fcntl`); the state lock guards one host, not several hosts sharing a volume.
- SIGINT shares the SIGTERM handler but only SIGTERM is tested. A job that ignores cancellation delays shutdown up to the budget, after which the process exits with code 1.
- A restored open circuit shows `last_error.at` as null and a generic restored-state message in memory (the original details are intentionally not kept).
- Earlier open items still apply: Phase 2 DB/Docker checks never run, Phase 3 pending review, MQTT/BACnet/EBO live evidence absent, Core duplicate handling unverified on PostgreSQL.
