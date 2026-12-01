# Task 1 verification follow-up — identity lock / migration 015

Date: 2026-11-29. Branch `main`, HEAD `145826cd23dc850ef1a67e877583c0cd926c44f8` (unchanged).

## Scope and DB safety

The writable target was verified before CLI work: PostgreSQL container `anzma-task0-isolated-db-1`, Compose project/network `anzma-task0-isolated` / `anzma-task0-isolated_default`, port binding `127.0.0.1:25450 -> 5432`, volume `anzma-task0-isolated_pgdata`; target DB was explicitly `anzma_task1`, role `task0`. The database returned buildings `MAIN-TOWER`, `DATA-CENTER-ANNEX`, source `CLI-TEST-1`, and ledger entry `015_identity_lock`. Every CLI write in this report used that database. No code/test/migration file was edited in this follow-up. The G1 chat suite below issued only analytics/chat HTTP reads; its route code uses SELECT queries. The connector E2E suite was not run because it writes ingestion data to the separate G1 database, outside the permitted target.

## CLI verification against `anzma_task1`

Invocation environment for each: `PGHOST=127.0.0.1 PGPORT=25443 PGDATABASE=anzma_task1 PGUSER=task0` in `anzma-task0-isolated-runner`. The proxy points to the isolated project's `db:5432`; the password was inherited and never printed.

| CLI command | Exit | Observed result |
|---|---:|---|
| `register-building --building-id 1 --building-code MAIN-TOWER` | 0 | Idempotent registration succeeded. |
| `register-building --building-id 1 --building-code OTHER-CODE` | 1 | Rejected; `Building not found or already has a different building_code; no change made.` |
| `register-building --building-id 999 --building-code X-1` | 1 | Rejected with the same not-found/different-code message; no change. |
| `set-backdate-limit --source-code CLI-TEST-1 --max-backdate-days 30` | 0 | Set to 30 days. No `trg_data_sources_identity_immutable` conflict. |
| `set-backdate-limit --source-code CLI-TEST-1 --use-default` | 0 | Reset to default 90 days. Read-back confirmed `max_backdate_days IS NULL`. |
| `set-backdate-limit --source-code CLI-TEST-1 --max-backdate-days 99999` | 2 | Argparse rejected the out-of-range value; output was limited to first five lines. |
| `set-backdate-limit --source-code NOPE --max-backdate-days 5` | 1 | Rejected: `Unknown source code.` |
| `revoke-key --source-code CLI-TEST-1 --key-prefix 29ee5a507db9` | 0 | Revoked. Read-back confirmed `revoked_at IS NOT NULL`; structured audit logged `KEY_REVOKED`, `SUCCESS`. The leaked key itself was not printed. |

`CLI-TEST-1` remains in `anzma_task1` as test residue. Per-command output is preserved in `evidence-task1-identity-lock-2026-11-29/01-*.log` through `08-*.log`.

## Suite results

Counts marked “prior result” below are from the supplied Task 1 verification context; they were not rerun here because that context explicitly said not to redo them. Where the prior count was not supplied, that is stated rather than inferred.

### PASSED

| Suite/check | Result |
|---|---:|
| Frontend/API | 42 passed (prior result) |
| Data integrity | 23 passed (prior result) |
| Day2 integration | 43 passed (prior result) |
| Envelope evidence | 5 passed (prior result) |
| Identity mappings unit | 7 passed (prior result) |
| Identity lock SQL | PASS (prior result; exact count not included in supplied evidence) |
| Freshness schema / admin / job | 7 / 5 / 7 passed (prior result) |
| Source liveness / freshness API / asset state | 6 / 6 / 6 passed (prior result) |
| Migration 015 idempotency | PASS: runner no-op after ledger registration; SQL applied twice (prior result) |
| `tests/unit/test_maintenance_candidates.py` | 13 passed, 0 failed, exit 0 using existing `/tmp/pt` venv (pytest 9.2.0) |
| CLI scenarios | 8/8 expected exit/results above |
| `git diff --check` | exit 0 after intent-to-add check; `git reset -- <two paths>` removed only those intent-to-add entries. |

### FAILED

| Suite | Failures | Cause | Pre-existing evidence / confidence |
|---|---:|---|---|
| `test_freshness_gaps` during the requested-variable runner command | 1/5; grouped run 41/42 | Ran Sunday at about 16:49 Cairo time, within configured 08:00–18:00 working hours; assertion expects `opened_in_work_hours=False`. A subsequent isolated run was 4/5 with the same failure. This is the known time-dependent assertion, not evidence of a Task 1 regression. | Prior Task 0 reproduction and current run; proven timing mismatch. The specifically requested unpatched outside-hours run remains NOT EXECUTED below. |
| `test_event_catalogue_migration` in the runner's existing image | 3/10 in saved pre-repair log; not rerun in this follow-up | The stale test compares the entire event table to a fixture containing only 14 classified events and asserts zero NULL classes. The separate 014 operational-event migration adds generic `offline_start`/`offline_end` as unclassified evidence, giving 2 NULL classifications. The claim that `access_denied` is missing from `EXPECTED["catalogue"]` is refuted: `tests/fixtures/event_catalog_014.json` includes it as `ACTIVITY`, and migration 014 line 47 also classifies it as `ACTIVITY`. | `evidence-2026-11-29-task0-repair/repro-event-catalogue.log`; fixture and migration source inspected. Pre-existing Task 0 failure, proven. The current host test has the separate Task 0 correction and its earlier saved result is 10/10; no DB-creating rerun was done under the Task 1 database-only write rule. |
| `test_g1_connected_chat` on the existing G1 runner image | 1/3; 2 passed | The image's test copy still expects `CCTV-CAM-02`; actual read-only API result is `CCTV-CAM-01`, matching the source-scoped MAIN-TOWER mapping. The Task 0 corrected host test expects CAM01 and previously passed 3/3. | Current run: `g1-connected-chat.log`; Task 0 pre-fix repro and post-fix host logs retained. Pre-existing stale test in the runner image, proven. |

The six historical failures were: three assertions in event catalogue migration, one freshness-gaps assertion, one connector checkpoint E2E assertion (11 in-range fixture events vs expected 8), and one G1 chat mapping assertion (CAM01 actual vs CAM02 expected). The Task 0 repair logs show the connector and corrected host test suites passed after their fixture/test expectations were made evidence-aligned. These are all pre-Task-1 issues.

### NOT EXECUTED

| Suite/check | Reason |
|---|---|
| `test_freshness_gaps` outside Cairo work hours, unpatched | Current local time at execution was Sunday about 16:49 Cairo; Sunday (ISO weekday 7) is a configured workday and it was before 18:00. No clock spoofing or test edit was used. |
| `test_connector_checkpoint_e2e` with its three required environment variables | Skip condition requires `ANZMA_G1_E2E_SOURCE_CODE`, `ANZMA_G1_E2E_SOURCE_KEY`, and `ANZMA_G1_E2E_PROJECT=anzma-g1-e2e-20261126`. Satisfying it would ingest into the G1 DB, but this task permits writes only to `anzma_task1`. |
| `test_identity_lock_sql` rerun / migration-015 reapply | Prior context says PASS; its inherited setup creates and drops separate `anzma_identity_*` databases, so it was not rerun under the database-write restriction. |

`test_g1_connected_chat` skip condition is `ANZMA_TEST_CORE_URL` and `ANZMA_TEST_OPERATOR_TOKEN`. Those were supplied only to the read-only test process as `http://127.0.0.1:8000` and the runner's already-configured operator token; the token value was never printed. It ran 3 tests, rather than skipping.

## Task 1 risk assessment

No observed failure is attributable to Task 1's identity lock or migration 015. Supporting evidence: migration 015 is recorded on `anzma_task1`; same-code building registration succeeds while conflicting identity changes are rejected; updating `max_backdate_days` succeeds, then clears to the default; the revoked credential reads back as revoked; previously supplied Task 1 suites passed. The observed failures concern a time-sensitive pre-existing freshness assertion, a stale event-catalogue test copy, and an old G1 test copy. The freshness test still needs the requested run outside work hours before its expected result can be confirmed in that condition.

## Final working-tree note

`git diff --check` exited 0. No commit or push was made. Task 1 and prior Task 0 modifications remain untouched. `g4_finish.patch` is still shown as deleted and was not restored or removed from its archive. **Pending human confirmation:** was moving `g4_finish.patch` to the archive intentional?
