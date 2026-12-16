# EBO scheduled current-value sync job: status

Written 2026-12-14. **Implemented and verified OFFLINE only (fake EWS invoker, loopback fake Core). ACCEPTED by the owner on 2026-12-14 AS OFFLINE-VERIFIED** (the limits and open decisions below stay open; this acceptance closes none of them, does not authorize any further step, and is not a production-readiness claim). Authorized by the owner as step 1 of the direct-EWS plan ("approve implementation of step 1"): the live read path and `build_sync` for the EBO adapter, tested against a fake client. The owner has NOT yet decided the timestamp source, the `State` to quality rule, the first point, or the Core and Docker authorizations; this step decides none of them.

## What was built (adapter only; nothing outside `connectors/ebo_ews/` changed except the new tests and this note)
| File | Change |
|---|---|
| `connectors/ebo_ews/live.py` (new) | `read_values`: scheduled read-only `GetValues` for the mapped ids. Requests are exactly five ids, with single-id requests for the remainder, so the existing probe budgets and the verified request shape are unchanged. Counts every problem; repairs nothing. |
| `connectors/ebo_ews/connector.py` | New public method `read_values(ids, cancelled=...)`; keeps the authentication breaker consistent with discovery; stores the pacing sleep. Discovery code unchanged. |
| `connectors/ebo_ews/registration.py` | New optional settings `mapping_path`, `origin`, `source_code` (all three together or none); a `GetValues`-only client when a sync is configured; `build_sync` and the job. |
| `tests/unit/test_ebo_sync.py` (new) | 38 tests. |
Not changed: SDK, engine, runtime, Core, ingestion contract 1.0, manifest (still `discovery.assets` only), descriptor (timestamps and quality still declared `unknown`), other adapters, the allowlist for discovery. No operational capability is declared: naming it is a product decision that is still open (Core's `KNOWN_CAPABILITIES` gap, `DESIGN.md` section 6).

## Behaviour
- **Off by default.** An instance without `mapping_path` is monitored exactly as before (connection test and health); it sends no `GetValues` and nothing to Core.
- **On only with an approved mapping.** With `mapping_path`, `origin` and `source_code`, the Site Mapping must be approved (digest-bound, by its sole approver) and must declare that same origin and source code; otherwise the instance fails at initialisation (category CONFIGURATION in the runtime) before any request to EBO. Maximum 1000 points.
- **Each run:** read the mapped ids only, with `GetValues`; normalise with the shared engine rules; deliver LIVE batches through the shared Core sink.
- **A reading is sent only if it carries a source timestamp with a zone, a numeric value and a quality from an explicit mapping rule for its State.** Otherwise it is dropped and counted (`timestamp_unavailable`, `timestamp_zone_unknown`, `quality_unmapped`, `value_not_numeric`, `unmapped`). The retrieval time is recorded only as evidence (`retrieved_at` in `source_metadata`), never as `observed_at`.
- **Honest outcomes.** A run is complete only if every id was read and nothing was dropped or reported as an error. The run detail lists counts, never ids or values.
- **Separated failure classes:**
  - Per-id errors EBO itself reports (for example `TIMEOUT` for an unreachable server) are counted as `ebo_<code>`; they do not fail the run and say nothing about whether a field device is online. All ids erroring still gives an incomplete run, not an exception.
  - A request that times out, fails in transport, or returns an unverified shape is counted against its ids; three failed requests in a row stop the run; if no request was answered at all the run raises a classified failure (TIMEOUT, CONNECTION or PROTOCOL).
  - A rejected login raises AUTHENTICATION at once, with no retry; the breaker stays open until the instance is reconfigured.
- **Pacing and cancellation:** the configured request delay is applied between requests; a runtime cancellation stops the run between requests and counts what was not read.
- **Read-only:** only `GetValues` is enabled on the sync client; `GetHistory`, `GetAlarmEvents`, `SetValues`, `Subscribe` and the rest are refused (tested).

## Evidence (offline; Python 3.11.9, pytest 9.2.0)
- New tests: 38 passed, stable over 4 runs. Existing EBO, runtime, contract and egress suites run before the tests were written: 844 passed. Full `tests/unit tests/contract`: **2547 passed, 1 skipped** (previous 2509 plus the 38 new tests).
- The fake invoker validates every request through the real `wire.request_kwargs`, so a request that breaks the verified shape or the probe budget fails the test.
- Mutation checks (temporary changes to the new adapter code, each reverted, files verified identical): 22 mutations, all caught after two gaps found by the check were closed with new tests (duplicate ids; a zero-valued count). They cover: chunks breaking the five-id budget, accepting unrequested or duplicate ids, no stop after repeated failures, a swallowed total failure, an unclassified authentication failure, ignored cancellation, removed pacing, uncounted failures, a breaker not kept open, removed approval or origin gates, a client enabled for more than `GetValues`, an unmapped id requested, incomplete runs reported complete, cancellation not passed on, a wrong delivery mode, partial sync settings accepted, the password leaking into the run detail, and the point limit removed.
- One defect found by the tests during development and fixed: a zero count recorded under `not_returned` made a clean run look incomplete.

## NOT done, NOT verified (so not claimed)
- **No real EBO request was made.** Whether a real EBO returns `TimeStamp` for `GetValues` is unknown; in the restored lab every item had `TimeStamp: null`, so against that data this job would send nothing (tested with that shape). Whether `State 0` means good, and the full `State` vocabulary, are unknown. The test `State` tokens are arbitrary.
- **No Core, PostgreSQL or Docker was used.** Delivery was tested against a loopback fake Core only.
- `GetHistory` and `GetAlarmEvents` are NOT part of this step: their timestamp and binding decisions are still open.
- **Path confinement is not applied:** `mapping_path` is not yet restricted to a configured directory (decision D14, not implemented). The EBO destination check (finding S-7a) is not implemented (separate approval).
- The first valid, timestamped, correctly mapped point reaching a disposable Core has NOT been achieved. Remaining: the owner's decisions below, a connected lab with a physically online device, a disposable Core with PostgreSQL (needs the Docker/PostgreSQL authorization), a Core source and key, and an existing mapped Core asset.

## Decisions
**Decided by the owner, 2026-12-14: `GetHistory` is the timestamp source.** (Recorded; approval to implement an offline history sync followed, see `ebo-history-sync-status.md`.) The `GetValues` sync above stays as accepted but, against the lab data, sends nothing because `GetValues` items carry no `TimeStamp`; it is not the route to the first valid point.

## Decisions still needed from the owner
1. The `State` to quality rule (an explicit mapping, never inferred).
2. The first point, its asset, metric and unit. It must map to a metric in Core's catalogue AND have a trend log; the only history item recovered in the lab is a pressure delta, which has no catalogue metric.
3. The Core source and key (the owner provisions them), and the Docker and PostgreSQL authorizations for a disposable Core.
4. New with the history decision: the window policy (fixed one-hour window each run, or a per-point watermark with bounded catch-up), whether to relax the one-id/one-hour probe budgets for scheduled use, and how to handle a Core `CONFLICT`.
