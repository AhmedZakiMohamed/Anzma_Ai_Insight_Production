# EBO scheduled history sync (GetHistory as timestamp source) — status

**Status: IMPLEMENTED, OFFLINE-VERIFIED ONLY. Acceptance by the owner is pending.** Date: 2026-12-14.
Authority: owner decision "Use GetHistory as the timestamp source", then approval to record it and implement the offline history sync.
Not a production-readiness claim. No EBO device, real Core, Docker or PostgreSQL was contacted. Evidence level: simulator/offline.

## What it does
A history instance is an EBO instance with `mapping_path`, `origin`, `source_code` (as for the values sync) PLUS `history_recovery_path` and
`history_recovery_sha256` (both required together; sha is 64 lowercase hex). Each scheduled run:
1. Sends ONE `GetHistory` request for the bound history item H (`03/`): one id, a one-hour window ending five minutes ago (the existing probe budget, validated by `wire.request_kwargs` at send time).
2. Verifies the reply through the existing `pipeline.process_history` with the hash-pinned H -> V binding: the reply must name exactly V (`11/`), the mapping must be approved and list V, origin and source code must match.
3. Keeps only rows with their OWN source timestamp (with zone) and an explicit `quality_rules` entry for their State; delivers them as `BACKFILL` through the shared Core sink. Everything else is dropped and counted (`timestamp_unavailable`, `timestamp_zone_unknown`, `quality_unmapped`, `value_not_numeric`, `source_unit_mismatch`). Retrieval time is never an observation time.
4. Reports `complete` only if EBO said there is no more data AND no continuation reference was present AND nothing was dropped.

The history and values modes are exclusive: a history instance enables `GetHistory` only on the default client and never sends `GetValues`.

## Files
- `connectors/ebo_ews/live.py`: `read_history` (single request, classified failures; refuses any operation but `GetHistory`).
- `connectors/ebo_ews/connector.py`: `read_history` method (keeps the authentication breaker open after a rejected login).
- `connectors/ebo_ews/registration.py`: settings validation, history client, `_history_job`.
- `tests/unit/test_ebo_history_sync.py`: 36 tests (fake invoker through the real client and the real request validator; the real runtime, `HttpCoreSink` and a loopback fake Core).
- Not changed: SDK, engine, runtime, Core, ingestion contract 1.0, manifest (`discovery.assets` only), descriptor (timestamps/quality `unknown`), other adapters, the discovery allowlist, `pipeline.py`, `history_recover.py`.

## Verification (all offline)
- New tests: 36 passed, stable over 3 runs together with the 38 values-sync tests (74 each run).
- Full `tests/unit tests/contract`: **2583 passed, 1 skipped, 523 subtests passed** (2547 before + 36).
- Mutation checks: 20 injected faults (cancellation, error classification, authentication breaker, wrong operation accepted, extra `GetValues` enabled, binding not applied, LIVE instead of BACKFILL, completeness rules, pin and settings validation, missing Core connection, delivery skipped, password in detail, value item requested instead of history item). One was first missed (the read helper accepting another operation); a test was added and it is now caught. All files were restored and compared byte for byte.
- Scope proof (pre/post file hashes, sorted by path): exactly 3 adapter files and 2 docs changed plus 1 new test file; Git status gained only `?? tests/unit/test_ebo_history_sync.py`; 0 staged; branch `main`; `local_out/diag` unchanged (14 entries).

## Known limits (documented, not hidden)
- **No watermark.** Each run asks for the fixed window ending five minutes before the run time. If runs are further apart than one hour, the gap is never fetched; if closer, rows are re-sent. Overlap relies on Core (identical rows are `duplicate`; a different value at the same time is `CONFLICT`, which fails the run with `CORE_REJECTED`). This is read from Core code only, never run against PostgreSQL.
- **One bound pair per instance.** A recovery file holds exactly one H -> V pair. The source identity of the binding is operator-declared (`operator_declared_unverified`), not proven by the files.
- **`MoreDataRef` is recorded and never followed**, so a run that returned a continuation reference is never called complete. The lab reply had `MoreDataAvailable=false` together with a reference (a contradiction), so on lab-shaped data the run reports incomplete.
- Delivery is delayed trend data (`BACKFILL`); freshness means the age of the last sample.
- The one history item recovered in the lab is a pressure delta; Core's catalogue has no such metric. The tests use a synthetic temperature mapping, and the State tokens in the tests are arbitrary.
- The lab's history rows were all `Value 0`, `State 0` from disconnected devices. Whether real rows are meaningful is unknown until a live device is connected.
- Real EBO behaviour of this request (a live `GetHistory` call) has never been exercised by this job.

## Still open (owner)
1. The `State` -> quality rule (until a rule is approved, every row is dropped as `quality_unmapped`).
2. The first point: asset, metric, unit (and the unit for `Unit "none"`); it must map to a catalogue metric and have a trend log.
3. The Core source and key; Docker and PostgreSQL authorizations for a disposable Core.
4. Window policy (fixed vs watermark with bounded catch-up), whether to relax the probe budgets for scheduled use, and how a Core `CONFLICT` should be handled.
5. D6–D9; any live EBO or Core contact (each needs separate explicit approval).
