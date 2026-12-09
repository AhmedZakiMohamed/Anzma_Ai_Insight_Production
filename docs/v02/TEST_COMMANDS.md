# Test commands and baseline (work order step 1, R3-15)

Baseline commit: `073d282` (branch `boxes/structure`), run 2026-12-08, Windows 11, Python 3.11.9.
Test-only changes made in this step are uncommitted on top of that commit.

## One-time setup (Git Bash, repo root)
```
python -m venv .venv                         # .venv/ is git-ignored (added to .gitignore)
.venv/Scripts/python -m pip install -r requirements.txt -r requirements-dev.txt
```
Installed (verified): pytest 9.2.0, fastapi 0.115.6, psycopg 3.2.3, psycopg2-binary 2.9.10, httpx 0.28.1,
python-socketio 5.12.1, python-dotenv 1.0.1. Tests import nothing else outside the standard library.

## (a) Unit suite (no database, no Docker)
```
.venv/Scripts/python -m pytest tests/unit -q -p no:cacheprovider -rfs
```
Result: `23 failed, 636 passed, 1 skipped, 1 warning, 344 subtests passed in 53.70s`

The review (`docs/reviews/WIP_LAYER_REVIEW_2026-12-07.md` §1) reported 638 pass / 21 known Windows failures.
Measured here: 636 pass / 23 fail (659 tests + 1 skip). Total matches (659); two more failures than reported
(the 2 `test_auth_authenticator` ones below; the cause was not investigated).

Failures, grouped:
| Count | Tests | Reason (from output) |
|---|---|---|
| 14 | `test_simulator.py` (4), `test_simulator_d3.py` (10) | `ValueError: simulator state directory must be private (mode 700)` (`connectors/reference_simulator/simulator/outbox.py:30`); POSIX permission check cannot pass on Windows |
| 6 | `test_backup_retention.py` (3), `test_restore_guards.py` (3) | `OSError: [WinError 193]` - the tests execute `.sh` scripts directly |
| 1 | `test_task5_static_parity.py::test_legacy_operational_service_has_no_production_importer` | path separator: `'tests\unit\...'` != `'tests/unit/...'` |
| 2 | `test_auth_authenticator.py::test_machine_token_is_limited_to_write_or_control_routes_and_not_socket_users`, `::test_socket_authenticate_reads_the_session_cookie_and_fails_closed_on_outage` | `AssertionError: True is not false`; Windows cause assumed, NOT verified |

Skipped (1): `test_simulator.py:194` - "NOT RUN: set explicit disposable staging Core/PG variables to run real-Core simulator checks".

## R3-15 guard (test-only change)
`tests/integration/pg_guard.py` + `tests/integration/conftest.py`: DB integration tests are refused unless
PGHOST and PGPORT are both set explicitly and PGPORT is in 18000-19999. The conftest aborts the whole
integration run (exit code 2, loud message). Verified:
- no PG* set -> "Refusing ... set PGHOST and PGPORT explicitly ..."
- `PGHOST=127.0.0.1 PGPORT=5432` -> "PGPORT=5432 is outside 18000-19999"
- `PGHOST=127.0.0.1 PGPORT=25443` -> refused the same way (exit code 2, refused in pytest_configure before collection)
Hard-wired `25443` removed from test_asset_state, test_freshness_api, test_freshness_gaps, test_freshness_job,
test_source_liveness (they now use the shared helper and the env values). The `test_data_integrity.py`,
`test_day2_integration.py`, `test_frontend_api.py` script entry points use the helper instead of `5432` defaults.
Other files still contain `os.environ.get("PGPORT","5432")` defaults but are unreachable under pytest (conftest
refuses first); direct `python file.py` runs of those are not guarded.
Other known unguarded entry points that still default `PGPORT` to 5432 (not changed; run them only with PG* set explicitly):
- `tests/scenarios/e2e_s1.py:35`
- `scripts/apply_migrations.py:100`
- `scripts/create_first_admin.py:77`, `:114`
- `scripts/freshness_admin.py:45`
- `scripts/ingestion_admin.py:54`
- `scripts/manage_users.py:102`, `:145`
- `scripts/task5_parity_compare.py:500`, `:534`
Note: tests that require `PGHOST=db` (run inside the compose container) cannot satisfy the rule on the host
and fail/skip with their own message when run on the host; inside the isolated runner the guard has a
narrow in-container exception (see section (c)).

## (b) Integration suite on a disposable stack (host-run; NOT the trusted baseline - use section (c) below)
```
cd <repo root>
export PGUSER=postgres PGPASSWORD=<throwaway> PGDATABASE=anzma ANZMA_API_TOKEN=<throwaway>
export DB_HOST_PORT=18432 API_HOST_PORT=18800 OLLAMA_HOST_PORT=18434
docker compose -p anzma-boxes-test -f deploy/compose/docker-compose.yml up -d --wait db
export PGHOST=127.0.0.1 PGPORT=18432
.venv/Scripts/python scripts/apply_migrations.py --allow-host-target anzma --yes
.venv/Scripts/python -m pytest tests/integration -p no:cacheprovider -q -rfEs --continue-on-collection-errors
docker compose -p anzma-boxes-test -f deploy/compose/docker-compose.yml down -v
docker compose -p anzma-boxes-test -f deploy/compose/docker-compose.yml ps -a     # must be empty
```
Only the `db` service is needed (compose still requires ANZMA_API_TOKEN to be set to interpolate the file). No API
or Ollama container was started; the three `*_HOST_PORT` overrides are set so that no default port (5432/8000/11434)
could be published. Migrations: the db image applies 001-012 on first start; the script applied 013-022
(output: `APPLIED 013_building_code_required ... APPLIED 022_connector_management`).

Result: `44 failed, 27 passed, 49 skipped, 23 errors in 943.90s (0:15:43)`. The stack was removed
(`down -v` output showed container, volume and network removed; `ps -a` empty; no `anzma-boxes-test` volume left).

Why the host-run integration suite is mostly not meaningful (reasons from output):
| Count | Reason |
|---|---|
| ~41 failures/errors (counts approximate) | tests assert "Run only inside the isolated Compose runner with PGHOST=db; host database connections are forbidden" (message seen 41 times in output): `test_maintenance_candidates_sql`, `test_tool_runner_sql`, `test_identity_lock_sql`, `test_identity_mappings_sql`, `test_envelope_evidence_validation` |
| 18 errors + 1 failure | per-gate DB env not set: `ANZMA_E3_TEST_DATABASE` (test_freshness_job, 7 errors + 1 failure in `test_db`), `ANZMA_E4A_TEST_DATABASE` (test_freshness_gaps, 5), `ANZMA_E4B_TEST_DATABASE` (test_source_liveness, 6) |
| 2 collection errors | `test_freshness_api.py` (needs `ANZMA_E5_TEST_DATABASE` anzma_e5_*), `test_multibuilding_g4.py` (needs `ANZMA_G4_DISPOSABLE_PROJECT` = a specific old project name and PGHOST=db) |
| 3 errors | `test_data_integrity.py`, `test_day2_integration.py`, `test_frontend_api.py`: `fixture 'name' not found` - these are scripts with a helper named `test`; run them as `python file.py`, not pytest |
| 2 failures | `test_building_code_migration.py`: its subprocess call of `apply_migrations.py` hits "Refusing local host target 127.0.0.1; pass --allow-host-target" (host-run vs container-run assumption) |
| 49 skips | account_tokens (10) and admin_api (8): need PGHOST=db + named DB; asset_state (6): needs ANZMA_G3_TEMPLATE_DATABASE; freshness_admin (5) + freshness_schema (7): ANZMA_E2_TEST_DATABASE; personal_access (7), dashboard_builder_api (2): named disposable DB; connector_checkpoint_e2e (1) and g1_connected_chat (3): need a G1 Core URL/token; remaining skips as listed in the pytest `-rs` output |
| 27 passed | the tests that need only PG* on the disposable port |

Conclusion: a trustworthy integration baseline needs the per-gate databases and the in-container runner (PGHOST=db),
which the per-gate scripts expect. That setup is not documented in one place; recommended follow-up before step 4.
Full per-test list for this run was produced with `-rfEs` (saved only in the agent scratchpad, not in the repo).

## (c) Integration suite in the isolated runner (trusted integration baseline)
Baseline: commit `073d282` (branch `boxes/structure`) plus the uncommitted step-1/1b changes. Re-run 2026-12-09.

### Command (Git Bash, repo root; needs Docker; nothing else)
```
bash scripts/test/run_integration.sh [logfile]        # default log: .test-logs/integration-run.log (git-ignored)
```
Exit code (propagated unchanged from the tests container): `0` every run passed (skips are not failures); `1` at least one
run failed; `2` refused/setup failed (guard, AUTH_DISABLED pre-check, pip, migrations, database creation); `3` db did not start.

What it does: project `anzma-boxes-it` (explicit `-p`); `up -d --wait db` (tmpfs data dir, `fsync=off`,
`synchronous_commit=off`, `full_page_writes=off`: throwaway database only; NO host port is published) -> `run --rm tests`
(repo bind-mounted read-only at `/app`, so uncommitted changes are tested) -> `down -v --remove-orphans`, then the script prints
`docker ps -a`, `docker volume ls`, `docker network ls` filtered on `anzma-boxes-it` (all three must be empty) into the log.
PGPASSWORD, ANZMA_API_TOKEN and the guard token are generated fresh on every run (anything in the caller shell is ignored),
passed only via the process environment, never written to a file or the log. If a repo-root `.env` exists, an empty file is
mounted over `/app/.env` (the file is never read) because `app/main.py` calls `load_dotenv()` and a developer `.env` with
`ANZMA_AUTH_DISABLED=true` silently disables all auth/RBAC. The compose override also sets `ANZMA_AUTH_DISABLED=false` and
`ANZMA_ENVIRONMENT=development`, and `in_container.sh` prints `AUTH_DISABLED = False` and refuses to run otherwise.

Inside the container (`scripts/test/in_container.sh`): guard check -> `pip install -r requirements-dev.txt` -> auth pre-check ->
`apply_migrations.py` (013-022) -> per-gate databases as `TEMPLATE anzma` copies -> independent groups run concurrently
(default 4 at a time, `ANZMA_TEST_JOBS`; the Docker Desktop VM here has 3.8 GB and 14 at once crashed it):
A_main (the files not listed below), A_sql1-3 (tool_runner + identity_lock, devices_offline + doors_after_hours, maintenance_candidates),
A_e2 (E2 gate DB: freshness_admin, freshness_schema), A_e3, A_e4a, A_e4b, A_e5, A_g3 (E3/E4A/E4B/E5/G3 gate DBs),
B/C/D/E (account_tokens, admin_api, personal_access, dashboard_builder_api, each with its own DB and opt-in env), three script
files run as `python file.py` (test_data_integrity, test_day2_integration, test_frontend_api), and G1_core_api.
The A_* groups hold 18 files; with the 2 G1 files they are the 20 files of the former single run A. Two of the 18
(`test_dashboard.py`, `test_chat_consistency.py`) contain no pytest tests (pytest collects 0 from them), so they are not exercised.
`ANZMA_TEST_JOBS` (host env, default 4) is passed into the container. A G1 setup failure is reported as a failed group
(overall exit 1), not exit 2.

G1 (`test_connector_checkpoint_e2e.py`, `test_g1_connected_chat.py`): `in_container.sh` creates an administrator with
`scripts/create_first_admin.py` and a source `TASK0-G1-REFERENCE` (building MAIN-TOWER) with `scripts/ingestion_admin.py
create-source` plus 5 `map-asset` calls (mappings as in `docs/checkpoints/evidence-2026-11-29-task0/g1-map-assets.log`), all on
the stack database `anzma_g1_it`. It starts the Core API (`uvicorn app.main:asgi_app`) as a process inside the tests container on
127.0.0.1:8000 (not published; the e2e test hard-codes `http://127.0.0.1:8000`, so a separate compose service would need extra
plumbing), signs in through `POST /auth/login` (`scripts/test/login_token.py`) and passes the session token as
`ANZMA_TEST_OPERATOR_TOKEN`. No Ollama is needed: the chat tests send `use_llm: false`.

### Guard (R3-15) - flagged for the owner
`tests/integration/pg_guard.py` accepts `PGHOST=db` + `PGPORT=5432` only if the process is in a container (`/.dockerenv`) AND
`ANZMA_TEST_RUNNER` equals `ANZMA_TEST_RUNNER_CONFIRM` and is a 32+ hex-character token. `run_integration.sh` makes a fresh token
per run and the compose override sets both variables from it; no fixed string in the repo satisfies the check. The host rule is
unchanged. Matrix test: `tests/unit/test_pg_guard.py` (9 tests: marker valid/invalid x in-container x db:5432/other, host refusals).

### Result (verified, last run; runner exit code 1)
| Run | Scope | Result |
|---|---|---|
| A_main / A_sql1 / A_sql2 / A_sql3 | remaining integration files | 21 / 23 / 17 / 9 passed |
| A_e2, A_e3, A_e4a, A_e4b, A_g3 | gate-DB files | 12, 8, 5, 6, 6 passed |
| A_e5 | test_freshness_api | 4 passed, 2 FAILED (see below) |
| B, C, D, E | account_tokens, admin_api, personal_access, dashboard_builder | 10, 8, 7, 2 passed |
| G1_core_api | connector e2e + connected chat | 4 passed (were 4 skipped) |
| F | test_multibuilding_g4 | NOT RUN (see below) |
| G | test_data_integrity / test_day2_integration / test_frontend_api | 23/23, 44/44, 42/43 |

Total pytest: 142 passed, 2 failed, 0 skipped. Scripts: 109 passed, 1 failed. Runtime: 97 s (the old runner needed 33 min for
run A alone). Most of the cost was fsync on the Docker volume plus about 1.2 s of database creation per test.
Teardown evidence is printed by the script after `down -v`: containers, volumes and networks removed; the three filtered lists were empty.
The built image `anzma-boxes-it-tests` stays in the local cache.

### Remaining failures (product side; tests and product code NOT changed)
The earlier 200 != 401 and "user API auth" failures were caused by the developer `.env` (auth disabled); fixed in the tooling.
With auth on, three checks fail:
- `test_freshness_api::test_freshness_filters_pagination_and_external_identifiers_only`: `GET /api/v1/freshness?building_code=DOES-NOT-EXIST`
  returns `403 AUTH_FORBIDDEN "The requested data scope is not available to this account."`; the test expects 200 with 0 items. Fails alone too.
- `test_freshness_api::test_retired_asset_omitted_snapshot_metadata_and_post_rejected`: `POST /api/v1/freshness` returns 503 (test expects 405).
  App log: `authorization lookup/audit unavailable: TypeError` from `app/main.py:259` (json.dumps of the audit detail:
  `Object of type object is not JSON serializable`, the bare `object()` is the `rbac.UNMAPPED` sentinel carried in `required_permission`, `main.py:111-113`).
Diagnosis (security-reviewer, 2026-12-09, read-only): #1 ambiguous (middleware denies unknown building codes for every user; contract
not decided), #2 product bug (every unmapped route gives 503 and is not audited; correct answer is 403, not 405), #3 product bug from
`80c4577` (`use_case.py:95-96` narrows tiles by `system_type` for restricted users; same family as M1). All three fail closed.
Fixes need an owner decision; see the work-order log.
- `test_frontend_api` "real PostgreSQL RBAC ...": the assert that `systems` equals `["HVAC", "ACCESS"]` fails; the response had only the HVAC tile
  although the fixture role has HVAC and ACCESS_CONTROL scopes in MAIN-TOWER.

### Not run: `test_multibuilding_g4.py` (run F)
Needs (1) `ANZMA_USER_SESSION_TOKEN` (feasible: create a user with `create_first_admin.py`, sign in as for G1) and (2) the H0 dump
`anzma_H0_20261118_1956.dump` (`docs/G4_MULTI_BUILDING.md` step 4): the test asserts fixed response hashes recorded on the H0 data
(2/6/12/8/12/4669/955/19/15; 19 alerts, 15 incidents); a database built from `db/init` has 0 alerts and fails. The dump is not in the repo and
was not found by name under `E:\Anzma Working` or the user profile (docs say it lived in `~/anzma_backups/` on another machine).
Not weakened; supply the dump to finish this item.
