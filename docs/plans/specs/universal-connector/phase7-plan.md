# Phase 7 plan: security, observability, reliability, deployment, production validation

Status: **PLAN. Decisions D1 to D5 APPROVED by the owner on 2026-12-14 (section 5a); D6 to D9 PENDING. Implementation is authorized package by package: P7-1 (runtime service) was approved on 2026-12-14 and is implemented and ACCEPTED by the owner as offline-verified (`phase7-p71-status.md`). P7-2 is planned (`phase7-p72-plan.md`); its decisions D10 to D14 are approved (2026-12-14); only its FIRST SLICE was authorized and is implemented offline, acceptance pending owner review (`phase7-p72-slice1-status.md`); the rest of P7-2 is NOT authorized. P7-3 to P7-7 are NOT started and need separate approval. No code, image, migration or live run exists for Phase 7.
Evidence labels: VERIFIED (ran), CODE (read in this session), UNVERIFIED (needs a real system).

## 1. Where we start (facts found by reading the code, 2026-12-14)

| Area | Current state | Label |
|---|---|---|
| Phase acceptance | Phases 4, 5 and 6-MQTT accepted by the owner on OFFLINE evidence only. Phase 2 DB/Docker checks were never run. Phase 3 pending owner review. | per status docs |
| The runtime is a library, not a service | `connectors/runtime` has registry, config, lifecycle, scheduler, Core sink, but no `__main__`, no service entry point, no HTTP/CLI surface, nothing that loads instance configs and runs the Scheduler as a process. | CODE (no `__main__.py`/`service.py`) |
| Container images | `connectors/runner/Dockerfile` (the Core "test connection" probe runner) copies only `sdk`, `engine`, `reference_rest`, `runner`. No image contains `runtime`, `ebo_ews`, `bacnet_ip` or `mqtt`. | CODE |
| Compose | `runner` service is opt-in (`--profile runner`) and is the probe runner only. No connector-runtime service exists. | CODE |
| CI | No `.github/` directory. No automated pipeline found in the repo. | CODE |
| Observability | Python `logging` only (`anzma.connectors.runtime`, `.runner`). No metrics, no counters exported, no tracing. The runner exposes `/health` (static "ok") and `/v1/test-connection`. Instance status is available in-process via `describe()`/status, not over any interface. | CODE |
| Persistence | No instance state persisted (no checkpoint, no config store, no file/DB writes in `connectors/runtime`). State (failure counts, circuit, last run) is lost on restart; instance configs are supplied by the caller. | CODE |
| Secrets | `SecretStore` protocol with `InMemorySecretStore` and `EnvSecretStore` (`ANZMA_SECRET_<REF>`). Secrets never in settings or repr (tested). No rotation, no external vault. | CODE |
| Core delivery | `HttpCoreSink`: bearer key, no redirects, no proxy, HTTPS required outside loopback, 8 MiB batch cap, 1 MB response cap, 401/403/429/5xx classified. No on-disk buffer: a batch that cannot be delivered is retried only through the scheduler's next run (data is re-read from the source). | CODE |
| Reliability logic | Retryable failures back off then open the circuit; non-retryable open it at once; `reset` needed. Per-instance probe lock (Phase 6). Backoff is `engine/retry.backoff_seconds`; jitter not verified. | CODE |
| Tests | 2275 passed, 1 skipped offline (unit + contract). Integration/scenario suites and PostgreSQL-backed runs were not part of the connector milestones. | VERIFIED (offline) |
| Real systems | No real EBO (lab shows only P5000, all zeros: see memory), BACnet device, MQTT broker, Core+PostgreSQL run exists for the runtime path. | UNVERIFIED |

Consequence: the largest Phase 7 gap is not hardening code; it is that **the runtime cannot yet be deployed at all** (no process, no image, no config source). Observability, reliability and production validation all depend on that first.

## 2. Principles for Phase 7 (from the project rules and your non-negotiables)

One runtime, one engine, one canonical model, one ingestion contract, no adapter bypass, read-only adapters, no protocol-specific change to Core. Phase 7 must not weaken any of these, must not alter ingestion contract 1.0, and must keep the production-readiness claim gated on evidence (section 6). Simulator, integration, real-system and production validation stay labelled separately.

## 3. Proposed work packages (each its own approval; recommended order)

Sized S/M/L by effort, not time. "Touches shared code" means SDK/engine/runtime/Core, which needs your approval per project rules.

### P7-0 Decisions (no code)
D1 to D5 are approved and recorded in section 5a. D6 to D9 remain pending (section 5); D6 (tooling authorizations) is needed before any Docker, PostgreSQL, CI or scanner work. P7-1 still needs its own approval.

### P7-1 Runtime service (process, config source, lifecycle) [L, touches runtime; adds a new module]
- A `python -m connectors.runtime` service that loads instance configs from a declared source, builds the registry (`default_registry()`), starts the Scheduler, handles SIGTERM with a bounded graceful shutdown (stop scheduling, let running syncs finish within a limit, no partial-batch claims).
- Operator surface (internal-network only): status of all instances, start/stop/reset, test-connection. Authenticated; no write access to vendor systems (read-only boundary unchanged).
- Config source and persistence are D1/D2.
- Acceptance: start/stop/restart tests offline with stub adapters; SIGTERM test; no instance auto-starts without an approved Site Mapping; two runtimes cannot run the same instance id unnoticed (answers the known "separate runtimes sharing an instance id" limitation) [needs D2].

### P7-2 Security [M, mostly new tests and config; runtime/sink touches small]
- Secrets: decide vault vs env vs mounted files (D3); redaction tests across logs, status, errors for every adapter (currently tested per adapter; add one cross-adapter sweep).
- Core key: scope, rotation procedure and a test that a rotated key is picked up without restart (or document restart).
- Network egress policy per adapter (peer-blocking already exists for the probe runner and MQTT; align BACnet/EBO/REST under one documented policy; no weakening).
- Operator surface authz (from P7-1), request size/time bounds, no secrets in `/health`.
- Dependency and image scan (needs a tool and approval to install/run it; see D6).
- Independent review: run the `security-reviewer` agent read-only on the runtime, sink and operator surface before acceptance.
- Output: threat-model note (STRIDE-style, one page) and a findings list.

### P7-3 Observability [M, touches runtime (additive)]
- Structured logs with fixed fields (instance id, adapter id, run id, category, never payloads or secrets).
- Metrics (D4: format): per instance run counts, success/failure by `ErrorCategory`, last-success age, consecutive failures, circuit state, batch size, delivered/rejected records, Core latency, probe-lock busy count, MQTT counters (superseded, unsolicited, partial). The counters already exist in run details; this exposes them.
- Health: liveness vs readiness separated; readiness means "scheduler running and config loaded", not "vendors reachable".
- Alert rules as a document (what should page someone): circuit open, no success for N intervals, Core 401/403, repeated `timestamp_in_future`.
- Acceptance: tests that metrics match run outcomes exactly and contain no secret/payload text.

### P7-4 Reliability [L, touches runtime/sink; needs your approval of the delivery design]
- Delivery semantics: today an undelivered batch is not buffered; the next poll re-reads. For polled current-value adapters this is acceptable, for history/event data it can lose data. Decide D5 (accept, or add a bounded durable outbox).
- Idempotency: batches carry a `batch_id`; Core duplicate handling of repeated retained/stale values is CODE-read only. Verify against real PostgreSQL (needs authorization).
- Restart recovery (D2), backoff jitter check, thundering-herd at startup (stagger first runs), bounded memory with N instances and large mappings, shutdown during delivery.
- Chaos-style offline tests with the existing simulators: Core 5xx/timeouts, slow Core, broker drops, partial responses, clock jumps.
- Soak test offline (hours, stub adapters) for leaks and drift, with an explicit duration agreed first.

### P7-5 Deployment [M, no shared-code changes expected]
- Runtime image including `sdk`, `engine`, `runtime` and the adapters, non-root, pinned base image and dependencies, read-only root filesystem where possible, healthcheck. Today's runner image is probe-only and stays as is.
- Compose service (opt-in profile first), `.env.example` entries, resource limits, restart policy, network isolation (runtime can reach Core and vendor networks only).
- Migration/rollback and upgrade procedure; backup of whatever state P7-1 persists.
- Building images or running compose needs Docker, which is currently disallowed; requires your authorization (D6).
- Note: Core migrations 013 and later were verified on disposable databases only; KI-004 stands.

### P7-6 CI and release gates [M]
- A pipeline definition (none exists) running unit, contract, integration suites and the mutation-style checks we rely on, plus lint/type/dependency scan. Which CI host is your decision (D6). Writing the file is safe offline; running it is not mine to do.

### P7-7 Production validation [L, needs real systems and your authorization for each]
Staged, each stage a separate approval, each result labelled:
1. Core + PostgreSQL 16 integration with the runtime and a simulator adapter (disposable stack, Docker).
2. Real MQTT broker (for example local Mosquitto, TLS on): resolves the MQTT unverified list.
3. EBO lab per the existing `ebo-core-pipeline` plan (restored lab currently shows only P5000, all zeros; on-site test pending).
4. BACnet/IP against a real or vendor-supplied device/simulator.
5. Pilot site: read-only, small point set, monitored, rollback ready.
Acceptance records exact versions, commands, outputs. Simulator results are never used to close a real-system criterion.

### Not in Phase 7 unless you decide otherwise
Modbus (blocked on the timestamp decision, D7), OPC UA (dependency approval, D8), BACnet MS/TP, write/control functions (separate approved design), multi-tenant scaling beyond the current model.

## 4. Recommended order and dependencies

P7-0 decisions -> P7-1 service -> (P7-2 security, P7-3 observability in parallel) -> P7-4 reliability -> P7-5 deployment + P7-6 CI -> P7-7 validation stages 1 to 5.
A pilot (stage 5) must not precede security review (P7-2), reliability tests (P7-4) and stages 1 to 2.
A smaller first slice, if you prefer a reviewable pilot: **P7-1 only, with stub adapters, offline** (service, config loading, graceful shutdown, status surface). Everything else builds on it.

## 5. Decisions needed from the owner (original proposals; D1 to D5 are now resolved, see 5a)

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 (APPROVED, see 5a) | Where do instance configs live? | (a) files/mounted volume, (b) Core database (approved Site Mapping already lives there), (c) a Core API | (a) for the first slice, (b)/(c) later; avoids a Core change now. A Core-side change is yours to approve. |
| D2 (APPROVED, see 5a) | Persist runtime state? | none (today) / local file / Core DB | Local file for circuit/failure state is enough to start; no state in Core without your approval. Also decides the duplicate instance-id guard. |
| D3 (APPROVED, see 5a) | Secrets source in production | env (today) / mounted files / external vault | Mounted files or the platform's secret store; env is the weakest (visible in process inspection). Your infrastructure decides. |
| D4 (APPROVED, see 5a) | Metrics format | Prometheus text endpoint / JSON status only / logs only | Prometheus text over the internal operator surface; no new dependency needed (hand-written exposition). |
| D5 (APPROVED, see 5a) | Delivery guarantee for non-poll data | accept re-read semantics / bounded durable outbox | Accept for current-value polling (all three adapters today); require an outbox before any history/event connector. |
| D6 | Tooling authorizations | Docker/compose, PostgreSQL disposable stack, CI host, scanners (install) | Authorize separately and narrowly, per stage. |
| D7 | Modbus timestamp policy | options A to D in the decision paper | Unchanged; not required for Phase 7. |
| D8 | OPC UA `asyncua` (LGPL-3.0) | approve after legal review / reject | Not required for Phase 7. |
| D9 | What "production-ready" means for the first release | which adapters, which site, which SLOs | Define before P7-7; criteria in section 6 are a proposal. |

## 5a. Recorded owner decisions D1 to D5

Approved by the owner on 2026-12-14, with all sub-decisions, as recommended in the D1 to D4 assessment. **This records decisions only. It does not authorize P7-1 or any implementation;** P7-1 needs a separate approval. D6 to D9 remain pending. These decisions do not change Core ingestion contract 1.0, Core, the SDK or the engine.

### D1 Configuration source: APPROVED
- File-based configuration, no Core change required.
- One versioned JSON file per connector instance.
- Configurations are loaded at startup only; a restart is required for changes.
- An invalid instance file must not prevent other valid instances from starting.
- Service-level settings come from environment variables.
- Secrets remain references only, never values.

### D2 Runtime state: APPROVED
- Persist minimal operational state in a local state directory.
- Bind persisted state to the instance configuration digest.
- Use atomic writes and a single-writer lock.
- Persist circuit state, consecutive failures, last success and last error category only.
- Never persist secrets, payloads or raw error text.
- Follow a one-runtime-per-site deployment rule for now.
- Treat corrupt state as a clean start with a prominent warning.

### D3 Production secrets: APPROVED
- Use mounted secret files in production.
- Retain environment-based secrets for development and tests.
- Resolve the Core ingestion API key through the same SecretStore abstraction.
- Prevent path traversal and unsafe secret-reference-to-path mapping.
- Document permissions, ownership and rotation behavior.
- Do not add an external vault or dependency.

### D4 Metrics: APPROVED
- Prometheus text exposition and a JSON status snapshot.
- Both derive from the same in-memory snapshot.
- Metric labels are limited to `instance_id`, `adapter_id` and error category.
- Never expose credentials, payloads, hosts, point IDs or raw error messages.
- The operator surface stays internal and protected.

### D5 Delivery guarantee: APPROVED
- Re-read semantics are acceptable for current-value polling.
- An outbox is mandatory before introducing history or event delivery where re-reading cannot guarantee reliable delivery.
- Core ingestion contract 1.0 is not changed.

### Implementation notes carried forward (from the assessment; not new decisions)
- Open points the approved text leaves to P7-1 design, to be settled when P7-1 is approved: the exact JSON file schema and format marker (for example `anzma-instance/1`); the state directory layout; how an unreadable instance file is reported.
- To verify in P7-1: whether stopping and starting an instance re-resolves its secrets (this determines whether rotation needs a full service restart).
- D3 file store: the secret-reference pattern allows `/`, `.` and `:`, so references must never map directly to paths; this needs a dedicated test.
- D2 corrupt-state policy trades lockout protection for availability; it is the approved choice, so the warning must be prominent and documented.

## 6. Proposed exit criteria before ANY production-readiness claim

All must have recorded evidence; otherwise the platform is not declared production-ready.
1. Runtime runs as a service from a built image, restarts cleanly, shuts down gracefully (VERIFIED in a container).
2. Security review done, no open High findings, secrets redaction sweep passes, key rotation procedure tested.
3. Metrics and health match actual outcomes; alert rules documented and each triggerable in a test.
4. Reliability tests (Core outage, broker drop, restart, duplicate delivery) pass; soak completed for an agreed duration.
5. Core + PostgreSQL integration run passes with the exact images to be shipped.
6. At least one real-system validation per adapter included in the first release (MQTT broker, EBO lab, BACnet device), each recorded separately from simulator results.
7. Rollback and upgrade procedures exercised once.
8. CI runs the suites on every change.
9. Earlier gaps resolved or explicitly accepted by you: Phase 2 DB/Docker checks never run, Phase 3 pending review, KI-004 migration 013 not applied to a live database, KI-014 text is stale (connectors now exist) and should be corrected.
10. Every outstanding blocker listed in one place and signed off by you.

## 7. Risks and unknowns

- No runtime service exists: P7-1 is new design work with real choices (D1, D2); it is the schedule risk.
- All adapter behaviour so far is simulator-modelled by the same author; real devices will differ (MQTT list in the acceptance review, BACnet/EBO lab limits).
- The EBO lab is unusable until the on-site test (all values 0; only P5000 present).
- No CI exists, so every regression guarantee we cite today depends on someone running the suite by hand.
- Docker and PostgreSQL are restricted by your standing instructions; P7-5 and P7-7 cannot be verified without them.
- Retained MQTT stale values and Core duplicate handling are unverified on a real database.

## 8. What I did and did not do for this plan

Read-only inspection of deployment files, runner, Core sink, runtime modules and status docs. No code or config changed, no tests run, nothing staged, committed or pushed. Only docs changed today: MQTT acceptance recorded in `phase6-status.md` and `phase6-mqtt-acceptance-review.md`, and this plan.
