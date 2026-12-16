# Phase 8: Connector runtime to Core integration, status

Updated 2026-12-15. Local working tree on `main`, **nothing staged or committed** (the whole `connectors/runtime/` and `connectors/engine/` trees were already untracked before this work).
Authorised by the owner as one consolidated plan ("yes i approve"). Ingestion contract 1.0 and Core's ingest code are unchanged.

## What was built
| Item | File |
|---|---|
| Bounded retry of the same `batch_id` on 429/5xx/network, `Retry-After`, plain-HTTP allow-list for internal hosts | `connectors/runtime/core_sink.py` |
| Per-instance Core key (`core_key_ref` in the instance file; the default key is now optional) | `connectors/runtime/{config,instance_files,lifecycle,engine,service}.py` |
| Runtime image | `connectors/runtime/Dockerfile` |
| Opt-in compose service `connector-runtime` (profile `runtime`, no published port, 3 volumes) | `deploy/compose/docker-compose.yml` |
| Source + key-file + asset-mapping provisioning (idempotent, never prints the key, key file 0400, never overwritten) | `scripts/provision_runtime_source.py` |
| Real-stack end-to-end test and its test-only compose override | `tests/e2e/test_runtime_core_e2e.py`, `deploy/compose/docker-compose.runtime-e2e.yml` |
| Offline tests | `tests/unit/test_runtime_core_delivery.py`, `tests/unit/test_provision_runtime_source.py`; two obsolete assertions about a mandatory default key updated in `tests/unit/test_runtime_service.py` and `test_runtime_service_process.py` |
| Docs | `docs/RUNTIME_DEPLOYMENT.md`, `deploy/examples/.env.example`, `docs/BLACK_BOX_ARCHITECTURE.md` (one paragraph) |

## Verified (direct observation, 2026-12-15)
`ANZMA_RT_E2E=1 python -m pytest tests/e2e/test_runtime_core_e2e.py -v`: **8 passed in 105 s**, against a disposable Compose project (real Core API container, real PostgreSQL 16, real runtime container, the Reference REST simulator as a real HTTP server on the runtime container's loopback). Torn down with `down -v`; no leftover container, volume or network.

| Acceptance criterion | Evidence |
|---|---|
| 1 Runtime starts | t1: operator status `phase=running`, no config errors |
| 2 Real adapter produces a valid batch | Reference REST adapter read 11 events over HTTP from the simulator and built contract-1.0 batches |
| 3 Sent through the real Core HTTP API | `HttpCoreSink` to the Core container; t2/t3 |
| 4 Core authenticates and validates | per-source keys accepted; t6: an unknown key gets 401 and the instance opens an AUTHENTICATION circuit |
| 5 Persisted in PostgreSQL | t3: 11 `event_records` with the fixture's ids and mapped assets, `ingestion_batches` accepted sum 11 |
| 6 Replay creates no duplicates | t3 (Core outage + retries gave exactly 11 rows); t4: a new batch of the same events is 11 duplicates / 0 accepted, the same `batch_id` returns an identical answer; still 11 rows |
| 7 Failures handled, recovery is safe | t1: Core stopped, failures recorded as CONNECTION, circuit stays closed, 0 rows; t2: Core back, runtime recovers by itself; t5: unmapped source rejected by Core (`ASSET_UNRESOLVED`), instance FAILED with CORE_REJECTED, 0 rows; t7: runtime restart keeps open circuits, no new rows |
| Secrets | t8: no Core key, bad key, vendor token or operator token in the runtime or Core logs; provisioning output contains no key |
| 8 Docs | `docs/RUNTIME_DEPLOYMENT.md` (deployment steps in it were exercised by the test's own sequence, but not followed by hand from a clean checkout) |
| 9 Real Core, not a FakeCore | the e2e test above |

Offline: `python -m pytest tests/unit tests/contract` (project venv deps in a separate scratch venv) exited 0 with no failures after the changes (run with `-x -q -q`, so no pass count was printed). Docker-dependent and DB-guarded integration suites (`tests/integration`) were not run.

## NOT verified / limits (read these)
1. **Only the Reference REST adapter was run against the real Core.** BACnet/IP, MQTT and EBO EWS still have only simulator/stub evidence. BACnet constants remain unverified against a real device; no real broker; **no EBO contact of any kind** was made (lab devices are still disconnected, owner decisions on EBO remain open).
2. **No durable outbox for the polled adapters** (BACnet, MQTT, EBO read current values). A Core outage longer than the retry budget (about 3 s per run) loses that interval's readings; only Reference REST re-sends a pending batch from its checkpoint. Not implemented (outside the approved scope); documented in `RUNTIME_DEPLOYMENT.md` section 6.
3. The e2e uses the simulator's synthetic events and a **disposable** database with the seed's `MAIN-TOWER` building. It lifts the 90-day back-date limit for its own test sources because the fixture is dated November 2026. It is opt-in (Docker, ~5 min), not part of `scripts/test/run_integration.sh`; the repo's DB guard (`tests/integration/conftest.py`) was left untouched by placing it in `tests/e2e/`.
4. Runtime operator surface is plain HTTP on the container's own loopback (the documented loopback mode); TLS for an off-host operator surface was not exercised here.
5. Provisioning's `--rotate` path and a lost-key path were not run against a database; only the key-file handling is unit-tested.
6. Metric/telemetry delivery through the runtime was not exercised (Reference REST sends events only); telemetry acceptance is covered by earlier in-process tests, not by this run.
7. Docker on this machine had exhausted its default network pools (many other projects exist); the e2e therefore pins its own subnet `10.240.77.0/24` (override with `E2E_SUBNET`). No other project, network or volume was touched.
8. Nothing was committed or pushed. The development database and the other Compose projects were not used.

## Next steps (not started; need a decision)
* Durable outbox for BACnet/MQTT/EBO if Core outages longer than seconds must not lose readings.
* Run a BACnet/MQTT adapter through the same real-Core harness (needs an approved Site Mapping and Core asset/metric mappings per point).
* Put `tests/e2e/` into a CI job that has Docker.
* Commit the untracked runtime/engine trees (only on your instruction).
