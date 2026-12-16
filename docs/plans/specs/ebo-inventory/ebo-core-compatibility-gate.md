# EBO -> Core -> analytics compatibility gate

Status: result of a read-only code trace plus an executable proof on a disposable database (`tests/integration/test_ebo_core_compat.py`,
`tests/integration/test_inventory_snapshots.py`). Data is synthetic and EBO-shaped. No live EBO request was made. This is NOT a production-readiness claim.

## 1. Flow as it exists today

```
EBO (EWS) --read--> EBO connector --inventory/1.1--> POST /api/v1/ingest/inventory-snapshots --> inventory_* tables (observed / authoritative_local)
                         |                                                                              |  (structure only; no mapping, no facts)
                         x  values / events / history: NOT read, no mapper                               v
                                                              operator decision (scripts/ingestion_admin.py map-asset -> IdentityMappings.map_asset)
                                                                                                          v
connector mapper (does not exist) --ingest 1.0--> POST /api/v1/ingest/batches --> telemetry_records / event_records / equipment_state_records
                                                                                                          v
                                           canonical tools (doors.after_hours, devices.offline_frequency, maintenance.candidates) --> envelope
```

Code locations: ingest route `app/api/ingestion_api.py`; validation, identity resolution, insert, idempotency `app/boxes/ingestion/impl/batches.py`
(`_resolve_asset`, `_validate_record`, `_insert_record`, `process_batch`); mapping `app/boxes/ingestion/types.py` (`IdentityMappings`) and `scripts/ingestion_admin.py map-asset`;
catalogue `db/init/anzma_schema_and_seed.sql`, `db/migrations/014_*`; tools `app/boxes/analytics/impl/tools/{doors_after_hours,devices_offline_frequency,maintenance_candidates,coverage,production_coverage}.py`;
EBO side `connectors/ebo_ews/{client,discovery,connector,inventory}.py`.

## 2. What the EBO connector can retrieve today

Manifest capability: `discovery.assets` only. `client.py` allowlist: `GetWebServiceInformation`, `GetContainerItems`, `GetItems`, `GetEnums`; `GetValues`, `GetHistory`, `GetAlarmEvents`, `GetAlarmHistory` are "later phases" and not callable; `EwsItem` deliberately drops Value/State.

| Category | Available today | Notes |
|---|---|---|
| Inventory (assets, hierarchy, points, metadata) | Yes | Asset = an EBO container that holds value items; `asset_type` = EBO type string; points carry `data_type` (boolean/float/integer/string/datetime/unknown), raw EBO `unit`, description/enum id. Completeness is explicit (`blocking_issues`). |
| Live values | **No** | Not read; no timestamp, quality or value exists in connector output. |
| Events (alarms, access, system) | **No** | Not read. Whether EBO exposes door-opened style events at all is unverified. |
| History / trends | **No** | Not read. The 24 INVALID_REFERENCE errors occur while listing history-type children; they are not data. |

## 3. Mapping tables (actual Core contracts only)

### 3.1 Inventory (EBO -> `inventory/1.1`, then reconciliation)
| EBO source | Core field / contract | Transformation | Validation | Supported today |
|---|---|---|---|---|
| container id (value-holding) | `inventory_snapshot_assets.external_id` (<=128) | none (rejected, never truncated) | `inventory.py` rules; Core re-validates | Yes |
| container name / location / parent asset | `name`, `location`, `parent_external_id` | `entry.asset_ancestor` | listed parent, no cycle | Yes |
| EBO type | `asset_type` (free text) | none | non-empty | Yes, but it is NOT a Core `system_type` |
| value item id / name / type / unit | `inventory_snapshot_points.external_id/name/data_type/unit` | type via `DATA_TYPES` | points reference a listed asset | Yes |
| source identity | `source_code` = `data_sources.source_code`, bound to the key | exact, case-sensitive match | `SOURCE_MISMATCH` | Yes (fixed in this gate: was case-insensitive and lowercase-only) |
| -> Core canonical asset | `asset_external_ids(source_id, external_id) -> assets.asset_id` | operator `map-asset` to an EXISTING `asset_code` | conflict + building-scope checks in `IdentityMappings` | Manual only; no tool lists inventory ids needing a mapping |

### 3.2 Live values (would use ingest 1.0 `telemetry`) - not producible today
| EBO | Core | Transformation | Validation | Supported |
|---|---|---|---|---|
| point id | `asset.external_id` (the mapped ASSET) + `metric_code` | needs point -> (asset, metric) table | metric in `metric_types`, compatible with asset system | **No mapping exists**; Core has no point entity |
| value | `value` finite JSON number | non-numeric (boolean/enum/string) cannot be sent | `INVALID_VALUE` | Partial by design (numbers only) |
| unit | `unit` must equal `metric_types.unit` (`C`, `%`, `kW`, ...) | connector converts (EBO unit strings differ) | `UNIT_MISMATCH` | No converter exists |
| timestamp | `observed_at` RFC 3339 UTC `Z`, not future, <=90 days old | connector converts to UTC | `INVALID_TIMESTAMP` / `FUTURE_` / `TOO_OLD` | EBO time format/zone unknown |
| quality | GOOD / UNCERTAIN / BAD | map EBO status | SDK default `UNKNOWN` is REJECTED | No EBO status mapping |
| no live value | no record (absence); Core freshness derives UNKNOWN | - | never `MISSING` quality | Correct by design |

### 3.3 Events (ingest 1.0 `event`) - not producible today
| EBO | Core | Notes |
|---|---|---|
| event id | `source_event_id` (<=128, natural key with source) | must be stable; derive deterministically if EBO has none |
| device id | `asset.external_id` (mapped) | unmapped -> `ASSET_UNRESOLVED` |
| event kind | `event_type` from the fixed catalogue, compatible with the asset's system type | catalogue: door_opened, access_granted, door_forced, door_held_open, access_denied (ACCESS_CONTROL); link_down/up (NETWORKING); camera_offline/online (CCTV); hvac_fault/recovered; fire_alarm_triggered/alarm_cleared; heartbeat; offline_start/offline_end |
| time | `observed_at` UTC Z | |
| severity | INFO/WARNING/CRITICAL | |

### 3.4 History: no Core contract for bulk trends other than `telemetry` records with `delivery_mode: BACKFILL`; not producible today.

## 4. Analytics trace (proved on a real DB)
| Use case | Needs | EBO connector can produce | Core ingests + persists | Analytics consumes | Missing |
|---|---|---|---|---|---|
| doors.after_hours | `door_opened` events on ACCESS_CONTROL assets mapped via `asset_external_ids`, `source_event_id`, building timezone explicitly set, coverage attestation for COMPLETE | No (no events read; unknown if EBO has them) | Yes (proved) | Yes: 2 after-hours openings counted, duplicates collapsed, result PARTIAL/`COMPLETION_NOT_CONFIRMED` until an attestation exists, COMPLETE with one | event retrieval; door asset creation + mapping; attestation writer (KNOWN_ISSUES) |
| devices.offline_frequency | explicit availability pairs with `event_class` FAULT_OPEN/CLOSE + `outage_class` AVAILABILITY: only link_down/up, camera_offline/online | No | Yes | **`offline_start`/`offline_end` are accepted but ignored** (event_class NULL); link_down/up counted (proved) | catalogue decision for EBO offline semantics; EBO devices are HVAC/BMS, which have no availability pair |
| maintenance.candidates | FAULT-class events + condition telemetry (HVAC `temperature` C; NETWORKING bandwidth/packet loss), attested event AND telemetry history, approved scoring policy | No | Yes | Fault count seen; **no score** (`POLICY_NOT_APPROVED`, `COMPLETION_NOT_CONFIRMED`) (proved) | alarm/value retrieval, point -> metric mapping, policy approval, attestation |

## 5. Compatibility matrix
| Area | Status |
|---|---|
| Inventory discovery + storage + completeness | Works (T2) |
| Inventory kept apart from operational data and from mapping | Works (proved: no fact, mapping or asset rows written; inventory id stays `ASSET_UNRESOLVED` for facts) |
| Reconciliation inventory -> canonical assets | Partial: same id space and `source_id`, but only manual `map-asset`; no unmapped-inventory listing |
| Live values / events / history from EBO | Missing (not read) |
| Point -> metric mapping and unit conversion | Missing |
| Event vocabulary for EBO offline/alarm semantics | Missing / decision needed |
| Coverage attestation writer | Missing (known issue) |
| Core ingest 1.0 for mapped assets, metrics and events | Works (proved) |

## 6. T2 design verdict
Compatible. Inventory is metadata, uses the existing source key and the `/api/v1/ingest/` family but a separate scope and tables, and never writes facts, `assets`, `asset_external_ids` or `connector_discovered_assets`. It does not create a second operational pipeline. One incompatibility was found and corrected: the snapshot source-code check was case-insensitive and lowercase-only, while Core source codes are case-sensitive and may be uppercase.

## 7. Blockers for a working EBO -> Core -> analytics pipeline (not guessed around)
1. Read operations for values, alarms/events and history are not enabled and have never been probed; EBO event semantics (door, offline) cannot be established without a live read, which was excluded here.
2. A point -> (asset, metric_code, unit conversion, quality) mapping is needed and has no home yet (connector-side configuration is the architecture's intended place).
3. Offline semantics for EBO: choose between mapping onto `link_down/up`, classifying `offline_start/end` as AVAILABILITY (catalogue migration), or declaring the use case unsupported for EBO.
4. Assets (system type, location) must exist in Core before mapping; nothing creates them from inventory.
5. A coverage-attestation writer, or an operator process, before any result can be COMPLETE.

## 8. Tests
Present: `tests/integration/test_ebo_core_compat.py` (identity, telemetry rules, doors, offline, maintenance, inventory separation), `test_inventory_snapshots.py`, unit and contract tests for `inventory/1.1`.
Missing: a product mapper test (no mapper exists); real EBO value/event fixtures; the characterisation goldens for the two new routes; an unmapped-inventory view test.
