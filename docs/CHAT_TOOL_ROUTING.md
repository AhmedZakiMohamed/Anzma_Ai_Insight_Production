# Chat tool routing (Step 2)

> This document describes `CHAT_MODE=router` (the default). The conversational mode (`CHAT_MODE=conversation`) is in `docs/CHAT_CONVERSATION.md`; it reuses these tools' read services and guards but lets the model write the reply behind a grounding verifier.

Code: `app/boxes/chat/impl/tool_router.py` (registry, validation, date resolution, selection), `answers.py` (execution),
prompt `app/boxes/model/prompts/chat_tool_router.v2.txt`. Tests: `tests/unit/test_chat_tool_routing.py` (mocked model only).

## Flow (unrestricted callers, `use_llm` on)
1. `select_tool()` sends the unmodified question, the six registered tool declarations and the `chat_tool_router` options to the Model box.
2. The reply is validated against the registry: one call only, known tool, no extra keys, typed/enumerated values, `hours` 1..168,
   `target` letters/digits/space/-/. only. Explicit `YYYY-MM-DD` dates must be written in the question; relative periods
   (`today, yesterday, last_7_days, last_30_days, this_month, last_month`) are resolved in code in `BUILDING_TIMEZONE`.
3. `authorize()` checks the caller's scope. A restricted caller never reaches the model and keeps the Step 1 scoped path (two analytics tools only).
4. The validated call runs through the existing read service. Nothing is validated twice differently: the same `_run_analytics`, `_alert_count_core`,
   `_camera_core`, `_metric_core`, `_incident_list` serve the keyword path and the model path.
5. No tool / invalid selection / model error -> the Step 1 keyword routing (a model error adds the "language model was unavailable" note).
   Missing essentials (no period, bare clock hour, no reading target) -> a clarification reply, never a guess.

| Tool | Read service | Parameters |
|---|---|---|
| `analyze_after_hours_doors` | Analytics `execute("doors.after_hours")` | dates or period, building_code; clock time parsed by code |
| `rank_offline_devices` | Analytics `execute("devices.offline_frequency")` | dates or period, building_code, system (NETWORKING, CCTV) |
| `count_alerts` | `chat_reads().alert_records` (`_alert_count_core`); critical without `open_only` -> `alert_event_counts` (the Dashboard's Critical events, `_alert_event_core`) | severity (warning, info, critical), open_only, hours |
| `list_open_incidents` | `chat_reads().open_incidents` / `open_incident_count` (`_incident_list`) | none |
| `list_offline_cameras` | `chat_reads().camera_status` (`_camera_core`) | none |
| `get_latest_reading` | `chat_reads().metric_latest` (`_metric_core`; CRAC "high?" questions use the threshold comparison) | metric (temperature, humidity), target |

## Known limits
- Live qwen2.5:7b accuracy is NOT TESTED; unit tests use mocked model replies. This Step changes the request the Model box sends
  (six tools, prompt v2); the contract tests that pinned the old request bytes were updated.
- Calendar weeks ("this/last week") and named months are not supported periods: the model is told to leave them out, so Chat asks for dates.
- Only the doors and offline-ranking tools take a building; the other four refuse a chosen building (KI-022).
- The model is now consulted for every question when `use_llm` is on (before: only door/offline questions): one extra model call of latency for the other questions.

## Dashboard parity (Step 3, 2026-12-13): what is shared now
Chat's fixed reads no longer hold SQL. `ChatReadsImpl` (Analytics box, `chat_reads.py`) calls the DB box's shared reads in
`app/boxes/db/impl/operational_reads.py` (re-exported by `app.boxes.db.api`) inside one read-only transaction and one scope
(`building_code`, `allowed_systems`).
- **Open incidents:** `open_incident_counts` / `open_incident_rows` with the Dashboard tile's scope predicate (status `<> 'resolved'`, location in the building, never an incident with an alert outside the allowed systems/building, no time window). The overview calls the same function.
- **Alert events (`Critical events`, `Alerts raised`; the `critical_alerts` key keeps its name):** `alert_event_counts` -> `dashboard_core._alert_counts`, window from `overview_window` (newest stored record). Questions without `hours` use the Dashboard's 24 h and say so. The Dashboard's **Open critical alerts** tile (`open_critical_alerts`, alert records) is the same filter Chat uses for "open critical alerts" (`operational_reads.alert_record_page`, severity critical, statuses open/acknowledged), but the tile has no time window.
- **Alert records:** `alert_record_page` (the Alerts list's filter, `ALERT_RECORD_WHERE`, plus open/acknowledged, window on `first_ts`, allowed systems). "Show/list alerts" returns the real records with details; counts say they are record counts.
- **Cameras:** `camera_status` uses the Dashboard's `latest_fault_state` rule (newest event per camera, ties by `event_id`); a CCTV camera with no status event is reported as *unknown*, not online.
- **Temperature/humidity:** `latest_metric_reading` / `latest_crac_temperature` read `v_telemetry_valid` (quality `BAD` excluded, as in every Dashboard KPI) inside the scope.
- **Not widened:** restricted roles still reach only the two scoped typed tools (KI-022). Chat's `get_alert` (playbook follow-up) is now scope-checked.
- **Remaining differences:** the Dashboard's incident tile and Chat both ignore a system *word* in the question (incidents of a named system stay out of scope, G-30); equipment-health and trends SQL keep their own (unchanged) copies of the fault-state CTE.
