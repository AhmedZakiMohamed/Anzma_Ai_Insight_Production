# Task 5 - Duplicate path comparison

Update 2026-12-11 (gap G-72/G-100): the code paths named below moved in steps 9-16 (tools, analytics, evidence, chat logic, ingestion, alerts); this document is not rewritten, see docs/BLACK_BOX_ARCHITECTURE.md section 8 for the current locations.

Update 2026-12-09 (work order 2026-12-08 step 6, owner decision R3-5): `POST /ask`, `app/api/chat_facts.py` and the unused chat SQL agent were removed. P1 and the comparisons that used it (C1-C4, C8; findings F-1, F-6 and the `chat_facts` halves of F-4/F-5/F-8) are retired; the rest of this document is kept as the Task 5 record.

**Status: static comparison updated; runtime comparison on the dedicated dashboard/API fixture suite passed 42/42.**
The model-generated SQL tool was disabled after the user approved the CEO architecture's approved-tools-only direction. Fixed parameterized SQL helpers remain for deterministic chat fallbacks.

## 1. Evidence levels

| Tag | Meaning |
|---|---|
| `S` | Static: read from the code (file/function named). |
| `X` | Executed in the authoring session without a database: `tests/unit/test_task5_static_parity.py` (23 tests) and the real `chat_facts._intent` routing probe. |
| `R` | Runtime on fixtures: produced by `scripts/task5_parity_compare.py` on a disposable database. **Not executed when this document was written** (no PostgreSQL/psycopg in the session). Every `R` cell below is `PENDING`. |

Verdicts: `MATCH` (same code or provably same semantics), `DIFFERS`, `DISJOINT` (different event vocabulary, answers different data),
`NOT COMPARABLE` (paths do not have equivalent typed behavior). A verdict marked `S` is a prediction from code until its `R` cell is filled.

Update 2026-12-13 (Step 3): F-4 and F-5 are resolved in code. Chat's fixed reads were replaced by the DB box's shared reads (`operational_reads.py`, register entry P2c) that the dashboard overview and the Alerts list also call; the `NOW()` window is gone and the three alert numbers are labelled and computed once each. Proof: `tests/integration/test_chat_dashboard_parity.py`; static guards: `tests/unit/test_operational_reads_shared.py`.

## 2. Path register (nothing here is deleted)

| ID | Path | Role | Production caller | Retire only when |
|---|---|---|---|---|
| P1 | `app/api/chat_facts.py` | six fixed chat answers | first step of `POST /chat` | its numbers equal the dashboard/tool numbers (section 4) and routing shadowing (F-1) is fixed |
| P2 | `app/api/chat_lite.py` restricted model assistant (`_agent_answer`, `_safe_sql`, `_run_readonly_sql`) | approved alert explanation; fixed SQL helpers remain for deterministic fallbacks | `POST /chat`; model receives only the approved `explain_alert` tool | unsupported building-data questions return the existing supported-scope fallback |
| P2b | `chat_lite` fixed helpers (`_camera_question`, `_alert_count_answer`, `_count_alerts`, `_incident_list`, `_metric_*`, `_hvac_temp_higher_fallback`) | non-model fallbacks | `POST /chat` | each has an equal typed/dashboard answer |
| P3 | `app/services/analytics/canonical.py` | legacy-shaped facade over the tools | `POST /api/v1/analytics/execute`, `chat_lite._operational_query` | n/a - canonical |
| P5/P6 | `app/domain/tools/doors_after_hours.py`, `devices_offline_frequency.py` | typed deterministic tools | via P3 only (registry is empty) | n/a - canonical |
| P7 | `app/domain/tools/maintenance_candidates.py` | typed tool | registered by `register_default_tools()` (Task 4); not called at app startup yet, so no live caller | n/a |
| P8 | `app/services/analytics/operational.py` | first G1 service | **none in `app/`**; one unit test (`tests/unit/test_reference_rest_g1.py`) | F-2 resolved + section 4 C5/C6 `R` = MATCH + approval |
| P9/P10 | `dashboard_core_pg.py`, `frontend_api.py` | dashboard KPIs | dashboard UI, shared by P1 | n/a - authoritative for KPIs |
| P11-P13 | `legacy/*` (deleted in step 21) | old schema chat/dashboard | none | removed with owner approval; entries dropped from the register |
| P14-P18 | `integrity_rules.CLOSERS`, `event_vocabulary.py`, view `v_camera_status`, migrations 014 | fault/recovery vocab copies | alert engine, DB | covered by `test_event_catalog_parity.py` |

`scripts/task5_parity_compare.PATH_REGISTER` holds the same list; `NoPathDeletedTests` fails if any listed file or symbol disappears.

## 3. asset_id or names? (identity basis)

| Query site | Joins/filters on | Returns | Name-keyed? |
|---|---|---|---|
| `dashboard_core_pg` (`SCOPE_CTE`, `_asset_status_rows`, `_alert_counts`, ...) | `asset_id`, system `code`, `building_id` | counts | **No** (S, X) |
| `frontend_api` | `asset_id`, system code, `building_code` -> `building_id` | rows with `asset_id` + `asset_name` | No |
| `chat_facts` SQL | `asset_id` joins, `st.code`, event type **names** (vocabulary, not assets) | text with asset **names**; `_conditions` returns `a.name AS asset` only | Input no; **output by name** |
| `chat_lite._lookup_asset_name/_lookup_location_name/_metric_latest` | substring match / `a.name = %s` / `a.name ILIKE` | values | **Yes** |
| `chat_lite._hvac_temp_higher_fallback` | `a.name ILIKE '%crac%'` | latest temperature | **Yes** |
| `chat_lite._camera_question` | `asset_id` group | `session_state.last_assets` = **names** (follow-ups would resolve by name) | Output by name |
| restricted model assistant | evidence returned by the approved alert explanation tool | bounded explanation | No model-authored SQL |
| tools / facade / `operational.py` | `asset_id` (+ `source_id`), evidence by `event_id` | `asset_code`, names for display | No |

Conclusion: the KPI paths are `asset_id`-based. The chat layer is `asset_id`-based in its SQL but **names cross the boundary** in outputs and in `chat_lite`
lookups. If two assets share a name (or one name is a substring of another) those chat paths become ambiguous. `C7` of the script measures this on the dataset.
Also: `chat_facts`/dashboard use psycopg 3 (`open_readonly`), `POST /chat` uses psycopg2 (`day2_connect`) - two drivers, two sessions, no shared snapshot.

## 4. Comparison table

| ID | Question | Paths | Static verdict | `R` (fixtures) |
|---|---|---|---|---|
| C1 | Critical alerts, last N h | dashboard `_alert_counts` vs `chat_facts._critical_alerts` | **MATCH** by construction: the chat calls the same function (S, X). Windows equal only if the dashboard is given the chat window (chat default 24 h, dashboard default = whole dataset). | PENDING |
| C2 | Status counts per system | dashboard vs `chat_facts._status/_system` | **MATCH** by construction (same two functions) (S, X) | PENDING |
| C3 | ACTIVE faults | `chat_facts._conditions` vs dashboard `latest_fault_state/active_fault_stats` | **DIFFERS** (F-6): no `event_id` tie-break; no retirement by resolved alerts | PENDING |
| C4 | Cameras offline now | `chat_facts._cctv` vs `chat_lite._camera_question` vs by-id reference | **DIFFERS** in scope: `_cctv` = CCTV only, before window end, plus "no data"; `_camera_question` = any asset, all time (S) | PENDING |
| C5 | Offline incidents per asset | tool vs facade | **MATCH** (facade wraps the tool; keeps only `outages_started_in_period > 0`) (S) | PENDING |
| C5 | same | tool vs `operational.offline_frequency` | **DISJOINT** (F-2) | PENDING |
| C5 | same | tool vs fixture oracle `connectors/reference_rest/fixture/expectations.json` | expected MATCH (camera-02 = 1, switch-02 = 1; generic `offline_start` not counted) | PENDING |
| C6 | Door openings after hours | tool vs facade vs `operational.doors_after_hours` | MATCH on well-formed data (S). Legacy lacks the `ACCESS_CONTROL` filter, `source_event_id` de-duplication, `door_forced` disclosure and coverage/timezone-provenance limits | PENDING |
| C6 | same | vs `chat_facts._system("ACCESS_CONTROL")` | **NOT COMPARABLE**: counts `door_opened` by type over a UTC window, all hours | n/a |
| C7 | Name ambiguity | name-keyed chat sites vs dataset | HAZARD only if duplicates exist | PENDING |
| C8 | Routing precedence | `chat_facts._intent` on typed-tool questions | **4 of 10 shadowed** (X, F-1) | n/a (executed) |

## 5. Findings

| # | Finding | Evidence | Needs |
|---|---|---|---|
| F-1 | `chat_facts` runs before the typed tools and matches by substring. "accessed", "access control" and any text containing "network" return a system status instead of the after-hours / offline analysis. Probes: "Which doors were accessed after 20:00 ..." -> `system:ACCESS_CONTROL`; "Which network devices went offline the most ..." -> `system:NETWORKING`; Arabic "اكسيس كونترول ..." -> `system:ACCESS_CONTROL`. | X: `test_routing_precedence_probe_matches_the_document` | behaviour change - needs approval |
| F-2 | Offline vocabularies are disjoint. Tool/facade read `event_class` FAULT_OPEN/CLOSE with `outage_class='AVAILABILITY'` (`camera_offline/online`, `link_down/up`). `operational.py` reads only `offline_start/offline_end`, which migration 014 leaves unclassified. On the reference fixture the oracle counts camera-02 and switch-02 and explicitly does not count the generic events; `operational.py` would do the opposite (ahu-03 yes, camera-02/switch-02 no). | S, X | confirm with `R` C5; then decide retirement |
| F-3 | `operational.py` has no caller in `app/`; its only user is one pure-logic unit test. Not deleted. | X | approval to retire after F-2 |
| F-4 | Dashboard and `chat_facts` use the latest stored record. The deterministic `_count_alerts` helper still uses `NOW()`, so its window differs on historical fixtures. The model prompt no longer tells the model to query by wall clock. | S, X | reconcile the remaining deterministic helper during its migration |
| F-5 | "Alerts" still has two meanings in fixed paths: `event_records` severity (dashboard, `chat_facts`) vs the `alerts` table (`_alert_count_answer`, status fallback). Model-generated SQL is disabled. | S, X | unify or label during the alert analytics migration |
| F-6 | `chat_facts._conditions` omits `er.event_id DESC` and the resolved-alert retirement used by the dashboard, so chat ACTIVE can exceed dashboard critical/warning. | S | confirm with `R` C3 |
| F-7 | Names cross the boundary (section 3). | S, X | `R` C7 |
| F-8 | Fault/recovery pairs now have one Python owner at `app/domain/analytics/equipment_health.py`; `dashboard_core_pg` imports that value. `chat_facts.PAIRS`, SQL `CASE` in `_faults`, `CLOSERS`, and the database view remain separate copies and still need parity review. | X | shared Python constant; remaining DB/catalogue copies are not yet reconciled |
| F-9 | Script caveat: `core.format_ts` truncates sub-second timestamps, so a window passed as strings may differ from the exact datetimes by <1 s. | S | none for whole-second fixtures |

## 6. Running the runtime comparison (the `R` column)

Use a disposable Compose project only (`docs/CHANGE_COORDINATION.md`, database safety rules). Load the dataset the way Task 0 did (seed + migrations + the G1 reference fixture).

```sh
# inside the disposable project's api/runner container; state target, port and database first
python scripts/task5_parity_compare.py --static-only
python scripts/task5_parity_compare.py --confirm-disposable "$PGDATABASE" --building MAIN-TOWER \
  --start 2026-11-01 --end 2026-11-07 --hours 168 \
  --oracle connectors/reference_rest/fixture/expectations.json \
  --out docs/checkpoints/evidence-task5
```

It refuses to run unless `--confirm-disposable` equals `PGDATABASE`, forces read-only sessions, and writes `results.json` and `comparison_table.md`.
Optional live-model audit: ask the six demo questions through `POST /chat` with `use_llm` true and false and compare `source` and the SQL in `sources[].text`.

## 7. Closing Task 5

Done when: (1) the `R` column above is filled from `comparison_table.md`, each DIFFERS has an owner or a decision; (2) `python -m unittest tests.unit.test_task5_static_parity` passes; (3) `git status` shows no deleted file apart from earlier tasks' own changes.
