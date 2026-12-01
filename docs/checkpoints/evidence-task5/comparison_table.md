# Task 5 parity run

- generated_at_utc: 2026-11-30T20:49:26.960789+00:00
- target: host=anzma-task2-sql-20261130-db-v2 port=5432 dbname=anzma_day2_test (read-only session)
- parameters: {"static_only": false, "building": "MAIN-TOWER", "start": "2026-11-01", "end": "2026-11-07", "hours": 168, "oracle": "connectors/reference_rest/fixture/expectations.json", "out": "docs/checkpoints/evidence-task5"}

| ID | Comparison | Paths | Expected | Verdict | Detail |
|---|---|---|---|---|---|
| C1 | Critical alerts, last 168 h | dashboard._alert_counts vs chat_facts | MATCH | MATCH |  |
| C1 | Critical alerts, last 168 h | dashboard._alert_counts vs dashboard.get_dashboard_summary | MATCH | MATCH |  |
| C1 | Critical alerts, last 168 h | dashboard._alert_counts vs run_sql reference (event_records, fixed window) | MATCH | MATCH |  |
| C1 | Critical alerts, last 168 h | dashboard._alert_counts vs run_sql model-style (event_records, now()-interval) | MAY_DIFFER | MATCH |  |
| C1 | Critical alerts, last 168 h | dashboard._alert_counts vs chat_lite._count_alerts (alerts table, now()-interval) | MAY_DIFFER | DIFFERS |  |
| C2 | Status counts per system [assets, ok, warning, critical, no_data, unknown], last 168 h | dashboard (_monitored_assets/_asset_status_counts) vs chat_facts._status | MATCH | MATCH |  |
| C3 | ACTIVE fault per (asset_id, fault type) at window end | chat_facts._conditions (names mapped to asset_id) vs reference: same pairs, event_id tie-break | MATCH | MATCH |  |
| C3 | ACTIVE fault per (asset_id, fault type) at window end | chat_facts._conditions (names mapped to asset_id) vs reference: dashboard semantics (tie-break + resolved-alert retirement) | MATCH | MATCH |  |
| C4 | Cameras currently offline (asset_id sets) | chat_facts._cctv offline list (names->asset_id) vs reference: CCTV, latest event before window end | MATCH | MATCH |  |
| C4 | Cameras currently offline (asset_id sets) | chat_lite._camera_question (names->asset_id) vs reference: all assets, all time | MATCH | MATCH |  |
| C4 | Cameras currently offline (asset_id sets) | chat_facts._cctv offline list vs chat_lite._camera_question | MAY_DIFFER | MATCH |  |
| C5 | Offline incidents per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool devices.offline_frequency vs canonical facade | MATCH | MATCH |  |
| C5 | Offline incidents per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool devices.offline_frequency vs legacy operational.offline_frequency | MAY_DIFFER | MATCH |  |
| C5 | Offline incidents per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool devices.offline_frequency vs fixture oracle (expectations.json) | MATCH | DIFFERS | {"only_in_a": [], "only_in_b": ["ext:camera-02", "ext:switch-02"], "value_diffs": {}} |
| C5 | Offline incidents per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | legacy operational.offline_frequency vs fixture oracle (expectations.json) | MAY_DIFFER | DIFFERS | {"only_in_a": [], "only_in_b": ["ext:camera-02", "ext:switch-02"], "value_diffs": {}} |
| C6 | Door openings after 20:00 per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool doors.after_hours vs canonical facade | MATCH | MATCH |  |
| C6 | Door openings after 20:00 per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool doors.after_hours vs legacy operational.doors_after_hours | MATCH | MATCH |  |
| C6 | Door openings after 20:00 per asset_code, 2026-11-01..2026-11-07, MAIN-TOWER | tool doors.after_hours vs fixture oracle (expectations.json) | MATCH | DIFFERS | {"only_in_a": [], "only_in_b": ["ext:door-north-01", "ext:door-south-01"], "value_diffs": {}} |
| C7 | Name-keyed lookups: ambiguity present in this dataset | name-keyed lookups (chat_lite._lookup_*, last_assets, chat_facts output) vs dataset (zero ambiguity expected for name use to be safe) | MATCH | MATCH |  |
| C8 | Typed-tool questions answered first by chat_facts (routing precedence) | expected: none shadowed vs observed chat_facts._intent hits | MATCH | DIFFERS | {"only_in_a": [], "only_in_b": ["Show access control door openings after 8 pm from 2026-11-01 to 2026-11-07", "Which doors were accessed after 20:00 between 202 |
