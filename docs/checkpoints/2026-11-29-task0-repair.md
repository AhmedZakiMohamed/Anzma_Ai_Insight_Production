# Task 0 repair and re-verification — 2026-11-29

## Scope and safety

- Branch `main`; start and end HEAD `145826cd23dc850ef1a67e877583c0cd926c44f8`.
- The original `docs/checkpoints/2026-11-29.md` and its evidence directory were left unchanged. This file and `evidence-2026-11-29-task0-repair/` are a separate supplement.
- No application code or migration was changed. No commit, push, branch operation, destructive Docker operation, or existing-volume modification was performed.
- The intentional removal `D g4_finish.patch` remains as recorded in the original checkpoint; the archive copy was not touched.

## Isolated database identities

Immediately before final verification, `docker inspect` and `docker port` showed:

| Container | Compose project/network | Database | Host binding | Data volume |
|---|---|---|---|---|
| `anzma-task0-isolated-db-1` | `anzma-task0-isolated` / `anzma-task0-isolated_default` | `anzma_task0` | `127.0.0.1:25450 -> 5432` | `anzma-task0-isolated_pgdata` |
| `anzma-g1-e2e-20261126-db-1` | `anzma-g1-e2e-20261126` / `anzma-g1-e2e-20261126_default` | `anzma_g1_task0` | `127.0.0.1:25451 -> 5432` | `anzma-g1-e2e-20261126_pgdata_task0` |
| `anzma-task0-g4-recheck-20261129-db-1` | `anzma-task0-g4-recheck-20261129` / `anzma-task0-g4-recheck-20261129_default` | `anzma_g4_task0` | `127.0.0.1:25452 -> 5432` | `anzma-task0-g4-recheck-20261129_pgdata` |

The G4 environment was newly created with a unique project, network, named volume and host port verified free before startup. Schema/seed and 003–005 were initialized in that disposable database; the official runner applied 006–014. The migration and schema evidence remains in `evidence-2026-11-29-task0-repair/g4-migrations.log` and `g4-verify-schema.log` (`OVERALL OK`). No host API port was published.

## Six baseline failures: cause and repair

1. **Event catalogue (3 assertions):** the migrations intentionally retain generic `offline_start` / `offline_end` for evidence compatibility but leave their class, outage class, and pairing null. The fixture lists the classified catalogue, not these generic entries. The previous test conflated the two. Updated `tests/integration/test_event_catalogue_migration.py` to assert classified parity separately, verify the generic entries remain unclassified and compatible, and compare rejected writes to the complete pre-write catalogue. No migration or canonical classification changed. Before: 7/10 passed, 3 failed. After: **10/10 passed**.
2. **Freshness gap work-hours assertion:** the test's moving `now` made the supposed off-hours instant fall into the Cairo work window. The implementation correctly uses the configured zone/schedule. Replaced the moving clock in `tests/integration/test_freshness_gaps.py` with fixed `2026-11-25T00:00Z` (02:00 in Cairo); retained the expected `False`. Before: 4/5, 1 failed. After: **5/5 passed**.
3. **Connector checkpoint count:** the half-open requested interval actually contains 11 fixture events, not 8: the 8 explicitly typed events plus 3 generic offline events. The connector returned those in-range source records, and generic offline events must be preserved without inferred classification. Updated `tests/integration/test_connector_checkpoint_e2e.py` to derive the expected IDs from the checked-in fixture and requested interval, assert exact accepted/stored IDs and uniqueness, and assert the 3 generic events remain unclassified. This is not a production filter defect; the fixed count assertion was stale. After: **1/1 passed**.
4. **G1 connected chat:** `camera-02` in this source is mapped to `CCTV-CAM-01` in `MAIN-TOWER`; `CCTV-CAM-02` belongs to `DATA-CENTER-ANNEX`. The old expected asset crossed the building boundary and contradicted the actual source mapping. Updated only the expected result and explanatory comment in `tests/integration/test_g1_connected_chat.py`; no mapping or authorization behavior changed. Before: 2/3, 1 failed. After: **3/3 passed**.

Focused suite logs are `event-catalogue-after.log`, `freshness-gaps-after.log`, `connector-e2e-after.log`, and `g1-connected-chat-after.log`. Initial independent reproductions are retained as `repro-*.log`.

## G4 recheck

The test guard in `tests/integration/test_multibuilding_g4.py` now accepts an explicit `ANZMA_G4_EXPECTED_PROJECT` override (default remains the original project name), allowing the test to run safely in the new disposable project. On the fresh project: **1/2 passed, 1 failed**. The building-code migration constraint test passed. The second-building test failed before ingestion: its five stored legacy hashes for overview, trends, equipment health, alerts, and incidents differ from the actual clean-project values; freshness, liveness, and gaps match. Actual hashes are in `g4-current-hashes.log`; failure is in `multibuilding-g4.log`. The mismatch is unresolved; no golden hash or application behavior was changed. G4 is not verified.

## Regression results after repair

Commands were executed against the named disposable runners/databases, except the Python unit suite, which ran in the temporary host venv `/tmp/anzma-baseline-2026-11-29`:

| Suite | Result |
|---|---:|
| `python -m pytest -q tests/unit` | **332 passed, 1 skipped**, 34 subtests; one deprecation warning |
| `test_event_catalogue_migration` | **10/10 passed** |
| `test_freshness_gaps` | **5/5 passed** |
| `test_connector_checkpoint_e2e` | **1/1 passed** |
| `test_g1_connected_chat` | **3/3 passed** |
| `test_identity_mappings_sql` | **4/4 passed** |
| `test_building_code_migration` | **2/2 passed** |
| `test_data_integrity` | **23/23 passed** |
| `test_day2_integration` | **43/43 passed** |
| `test_devices_offline_frequency_sql` | **12/12 passed** |
| `test_doors_after_hours_sql` | **5/5 passed** |
| `test_envelope_evidence_validation` | **5/5 passed** |
| `test_maintenance_candidates_sql` | **8/8 passed** |
| `test_freshness_schema` | **7/7 passed** |
| `test_freshness_admin` | **5/5 passed** |
| `test_freshness_job` | **7/7 passed** |
| `test_source_liveness` | **6/6 passed** |
| `test_freshness_api` | **6/6 passed** |
| `test_asset_state` | **6/6 passed** |
| Frontend/API (includes 16 contract vectors) | First run **41/42**, then traced run and exact rerun **42/42 passed**. The first rate-limit test failure was non-reproducible; all logs retained. |
| Chat consistency | **31/31 checks passed** |
| Dashboard smoke | **PASS** (smoke script; no test count) |
| G4 multibuilding | **1/2 passed, 1 failed** (see above) |

The event-catalogue parity test had already passed **8/8** in the original Task 0 run; this repair changed only the integration migration test, not the parity fixture or application catalogue. Full run outputs are preserved under `evidence-2026-11-29-task0-repair/`; earlier unaffected-suite logs remain in `evidence-2026-11-29-task0/`.

## Reference outputs

The original actual tool outputs remain untouched at `evidence-2026-11-29-task0/references/{doors-after-hours,devices-offline-frequency,maintenance-candidates}.json`. All three report `complete: false` and a `COMPLETION_NOT_CONFIRMED` limitation with reason `no coverage provider is configured`. `app/domain/tools/coverage.py` confirms that without a trusted `CoverageProvider`, results are PARTIAL. Therefore completeness cannot be generated from the available evidence without adding trusted coverage wiring; outputs remain **PARTIAL**, not COMPLETE.

## Final checks and status

- `git diff --check`: exit 0.
- HEAD unchanged; no commit or push.
- Relevant current worktree changes: `tests/integration/test_connector_checkpoint_e2e.py`, `tests/integration/test_event_catalogue_migration.py`, `tests/integration/test_freshness_gaps.py`, `tests/integration/test_g1_connected_chat.py`, `tests/integration/test_multibuilding_g4.py`; intentional archived-patch deletion `g4_finish.patch`; original and supplemental checkpoint/evidence files under `docs/checkpoints/`.
- Overall verdict: **PARTIAL**. All six known baseline failures are repaired and their focused suites pass, but G4 hash parity is still failing and all reference outputs remain PARTIAL for lack of trusted completeness evidence.

## Follow-up read-only diagnosis of G4 baseline hashes

On 2026-11-29, read-only queries against the isolated G4 target (`anzma-task0-g4-recheck-20261129-db-1`, project `anzma-task0-g4-recheck-20261129`, DB `anzma_g4_task0`, port `127.0.0.1:25452`, volume `anzma-task0-g4-recheck-20261129_pgdata`) returned: telemetry 4669, events 955, assets 12, buildings 2, alerts 0, incidents 0. This differs from the H0 snapshot counts recorded in the original checkpoint (alerts 19, incidents 15). The G4 test compares fixed hashes before it runs `/alerts/run`; therefore its initial public snapshot is being compared against a different operational dataset. This establishes a test-data baseline mismatch. It is **likely, not proven**, that the missing precomputed alert/incident state accounts for the response hash differences; we did not recreate H0 alert/incident rows or rewrite hashes because that would require database writes and exact legacy snapshot replay. The G4 check remains unresolved and Task 0 remains PARTIAL.
