# Universal Connector Platform: Phase 2 status

Local record, nothing staged or committed. Branch `main`, HEAD `f59818e`, working tree 267 changed paths (2026-12-14).
Baseline and environment: `baseline-record.md` in this folder.

## Status (owner decision)

| Item | Status |
|---|---|
| Implementation | **ACCEPTED** |
| Offline tests | **PASSED**: `tests/unit` + `tests/contract` 1933 passed, 1 skipped, 523 subtests passed |
| Golden baseline | **PASSED**: `tests/unit/test_connector_baseline.py` 2 passed; `golden.json` sha256 `84d2e1e6...70ff42` unchanged |
| Database integration checks | **ACCEPTED-PENDING VERIFICATION** (not run) |
| Docker image builds | **ACCEPTED-PENDING VERIFICATION** (not run) |
| Full Phase 2 acceptance | **PENDING** |

The one skip is `tests/unit/test_simulator.py:202` (real-Core simulator, needs a disposable Core and PostgreSQL).

## What Phase 2 delivered (`connectors/engine/`)

| Module | Responsibility | Adapters using it |
|---|---|---|
| `mapping.py` | approved Site Mapping, digest, approver, origin binding, `PointMapper`, inventory cross-checks, `MappingPolicy` | EBO (via the compatibility wrapper `ebo_ews/mapping.py`) |
| `units.py` | canonical metric units, closed conversion table, `finite` | EBO (through mapping) |
| `records.py` | `utc_z`, `retrieval_stamp`, `event_record` | EBO (`normalize.py`), Reference REST (`canonical_batch`) |
| `batch.py` | ingest 1.0 envelope | EBO (`batch.py`), Reference REST (`canonical_batch`) |
| `retry.py` | backoff arithmetic, retryable statuses, `Retry-After` | Reference REST (upstream request, Core push) |
| `errors.py` | `ConnectorError` with optional SDK `ErrorCategory` | Reference REST, engine |

Deliberately NOT extracted (only one adapter has the behaviour): telemetry record construction, evidence and the approval gate
(EBO); checkpoint/outbox and Core submission (Reference REST). Timestamp parsing differs per adapter (precision) and stays local.
The Core sync worker and any runtime are not moved.

Changed deployment files: `connectors/reference_rest/Dockerfile` and `connectors/runner/Dockerfile` each gained
`COPY connectors/engine ./connectors/engine` (without it both images fail on import).

## Offline evidence that stands in for, but does not replace, the Docker builds

Copying only the directories each Dockerfile copies into a temp folder and importing the entrypoints from there:
`reference_rest` (`sdk`, `engine`, `reference_rest`) imports `server`, `connector`, `engine.batch`; `runner`
(`sdk`, `engine`, `reference_rest`, `runner`) imports `runner.service`. A negative control without `engine` fails with
`ModuleNotFoundError: connectors.engine`. This proves the import closure only, not that the images build or start.

## Verification still to run (needs Docker; nothing below has been run)

Run from the repository root. Docker Desktop must be started by the owner first.

### 1. The three database integration tests

The sanctioned way is the isolated runner. It creates a disposable compose project (`anzma-boxes-it`) with its own PostgreSQL that
publishes no port, generates fresh credentials and tokens each run, runs the tests inside the compose network, then tears
everything down with `down -v`. It does not use or modify any other database:

```
scripts/test/run_integration.sh .test-logs/phase2-integration.log
```

It runs the whole integration suite, not only the three files. In `scripts/test/in_container.sh`:
- `tests/integration/test_ebo_core_compat.py` and `tests/integration/test_inventory_snapshots.py` run in group `A_main`.
- `tests/integration/test_connector_checkpoint_e2e.py` runs in group `G1_core_api`, together with `test_g1_connected_chat.py`.

Exit code 0 = all passed, 1 = a failure, 2 = refused or setup failed. Read the log for those three files. A skip of the checkpoint
test means its gate variables were not set, and a skip does not count as a pass.

Do NOT point the tests at a normal development database: `tests/integration/conftest.py` and `tests/unit/test_pg_guard.py` refuse
any `PGHOST`/`PGPORT` that is not an explicit disposable host port in 18000-19999 (or the in-container runner). Do not bypass that.

### 2. Docker image builds (build context is the repository root)

```
docker build -f connectors/reference_rest/Dockerfile -t anzma-reference-rest:phase2-check .
docker build -f connectors/runner/Dockerfile        -t anzma-connector-runner:phase2-check .
```

Import smoke checks that do not start a server or open a network port:

```
docker run --rm --entrypoint python anzma-reference-rest:phase2-check -c "import connectors.reference_rest.server, connectors.engine.batch; print('ok')"
docker run --rm --entrypoint python anzma-connector-runner:phase2-check -c "import connectors.runner.service as s; print(s.CONNECTOR_ID)"
```

Expected: `ok`, and `anzma.reference-rest`. Equivalent compose build of the runner (no start):
`docker compose -f deploy/compose/docker-compose.yml --profile runner build runner` (the compose file needs its usual env
interpolation values; the commands above avoid that).

When these pass, record the log and the image ids here, and Phase 2 full acceptance can move from PENDING to ACCEPTED.
