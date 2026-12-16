# Universal Connector Platform: Phase 3 status (EBO as the first standard adapter)

Local record, nothing staged or committed. Branch `main`, HEAD `f59818e` (2026-12-14). Offline work only: no Docker, no live EBO
request, nothing sent to Core, no database touched.

## Status

| Item | Status |
|---|---|
| Implementation | **DONE, offline** (scope below) |
| Offline tests | **PASSED**: `tests/unit` + `tests/contract` 1948 passed, 1 skipped, 523 subtests passed (Phase 2 baseline: 1933 passed; +15 new) |
| Focused EBO / SDK / engine / conformance set | **PASSED**: 490 passed |
| Golden baseline | **PASSED**: `test_connector_baseline.py` in both runs; `golden.json` sha256 `84d2e1e6...70ff42` unchanged |
| Phase 2 database checks, Docker builds | **ACCEPTED-PENDING VERIFICATION** (unchanged, not run) |
| Live EBO behaviour of operational reads | **NOT VERIFIED** (forbidden in this phase) |
| Phase 3 acceptance | **PENDING OWNER REVIEW**: offline evidence supports it; it is not claimed |

The one skip is `tests/unit/test_simulator.py:202` (real-Core simulator, needs a disposable Core and PostgreSQL).

## Finding that shaped the scope

Before this phase EBO already used the engine for mapping, units, timestamp formatting, the event record and the batch envelope,
and its client errors already carry SDK `ErrorCategory` values. What it lacked was proof, in the SDK's own terms, that what it
builds is a valid canonical batch, and guards that stop its descriptor from drifting from the code. Phase 3 adds those, and
removes the one remaining private copy (the quality vocabulary). It deliberately does NOT declare operational-read capabilities:
the client has no live read path for `GetValues` / `GetHistory` / `GetAlarmEvents` (they are opt-in probe operations only), so
declaring `telemetry.*` / `events.history` would be a claim EBO cannot back. Source timestamps and quality stay declared `unknown`.

## Files changed by this phase

| File | Change |
|---|---|
| `connectors/engine/mapping.py` | `QUALITIES` is now `connectors.sdk.quality.CORE_QUALITIES` (same values; one vocabulary; the mapping still cannot name UNKNOWN) |
| `connectors/sdk/conformance.py` | new reusable `check_ingest_batch(batch)`: offline mirror of Core ingestion 1.0 shape rules, stricter where Core is lenient (explicit quality, no unknown fields, source_metadata present). Asset key set (exactly one of `asset_code` / `external_id`, `asset_code` format, `external_id` 1..128) and the opaque objects (`source_metadata`, `details`: object, at most 8192 bytes of `json.dumps(ensure_ascii=False, separators=(",", ":"))` in UTF-8) follow Core `batches.py` exactly. NOT covered (need a clock, per-source settings or Core's database): future/back-date limits, metric/unit/event-type registry, plausibility ranges, building registration. It is NOT part of `run_conformance`. Existing checks untouched |
| `tests/unit/test_ebo_phase3.py` | new, 15 tests |
| `docs/plans/specs/universal-connector/phase3-status.md` | this record |

No file under `connectors/ebo_ews/` was changed: its public API, CLI and behaviour are identical. Core ingestion 1.0, the manifest,
the descriptor, the allowlist and the mapping approval logic are untouched.

## What EBO now adopts

- Engine: mapping (approval digest, origin binding, exact-id lookups, closed conversions), quality vocabulary, UTC formatting, event record, batch envelope (all asserted by identity in tests, so a private copy would fail them).
- SDK: manifest + descriptor agreement, error taxonomy, conformance suite, and now the ingest 1.0 batch check on real pipeline output (values and alarms; history shares the same normalise/envelope path and is covered by `test_ebo_pipeline`).
- Drift guards: descriptor `max_batch_size` equals the real chunk size; required config names exist on `EboConfig` and the password is secret and hidden from `repr`; declared capabilities equal implemented methods; operation allowlists hold only reviewed `Get*` reads and no write-looking names.

## What stays EBO-specific, and why

EWS SOAP + Digest transport and the hard operation allowlist; WSDL-shaped parsing (`wire`); container-tree discovery and its
completeness reporting; the mapping policy (denied offline/link/camera event types, decision 3); the evidence/approval gate,
retrieval evidence and drop-and-count bookkeeping (`pipeline`, `normalize`, `evidence`); history-id recovery and binding; the
probe tooling. Each is either vendor behaviour or exists in only one adapter today, so extracting it would be speculation.
EBO's own pacing (`request_delay`, one retry after a pause) is not the HTTP backoff of `engine.retry`, so it was not merged.

## Not verified / open

- Anything that needs live EBO (operational reads, timestamp and quality behaviour of real replies). Capabilities stay undeclared until a separately approved probe proves them.
- Phase 2 database integration tests and Docker image builds (commands in `phase2-status.md`).
- `graphify update .` was not run (it rewrites tracked graph files; left to the owner).
- Descriptor lists `discovery.points` while manifest 1.0 lists only `discovery.assets`; this is allowed by the SDK (manifest cannot express it) and unchanged.
