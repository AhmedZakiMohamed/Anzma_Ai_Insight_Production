# T3 — EBO operational data connector (design)

Status: DESIGN ONLY. No code, no live EBO request. Companion: `live-probe-plan.md` (awaiting separate approval).
Owner decisions 1-6 and the nine T2 decisions are approved (see section 9). Core semantics are not changed by this design.

## 1. Verified starting state (2026-12-14)

| Item | Observed |
|---|---|
| Branch / tree | `main`, 234 uncommitted changes (T2, gate, frontend, chat work). Nothing committed or pushed this session. |
| Last commit | `f59818e` (frontend contract refresh 2). T2 and the connector are all uncommitted. |
| claude-mem work state | list `ebo-core-pipeline` was still `todo` (owner decisions pending); now superseded by the approvals. |
| Tests (baseline) | `pytest tests/unit -k "ebo or inventory or box_boundaries"`: 266 passed, 1 skipped (scratch venv; the project `.venv` has no pytest). |
| Connector | `connectors/ebo_ews/`, manifest capability `discovery.assets` only. Allowlist = `GetWebServiceInformation, GetContainerItems, GetItems, GetEnums`. `EwsItem` drops Value/State. |
| **WSDL** | **No `.wsdl`/`.xsd` exists on this machine.** `DESIGN.md` says shapes follow a live structure dump (`wsdl-shape`), but that command only describes the four allowlisted operations and its output was not saved. **The request/response shapes of `GetValues`, `GetHistory`, `GetAlarmEvents` are therefore unverified.** Nothing below guesses them. |
| Local discovery data | `local_out/discovery.json` (gitignored): 26 assets, 805 points (430 boolean, 185 integer, 172 float, 16 string, 2 datetime); units: 775 none, 30 with a unit (`h` 18, `ms` 9, `min`, `kVA`, `kW`); skipped 117 alarm items, 1 history item, 175 graphics; errors 68 TIMEOUT + 24 INVALID_REFERENCE. |
| Core | `POST /api/v1/ingest/batches` (contract 1.0): telemetry / event / state; first-write-wins; `UNIT_MISMATCH` if unit != canonical; 90-day back-date limit; `ASSET_UNRESOLVED` for unmapped ids. Metric catalogue: temperature C, humidity %, power_kw kW, cpu_load %, packet_loss %, bandwidth_util %, smoke_level %/m, camera_fps fps. |
| SDK | `TelemetryReading` is keyed by `point_external_id` with no asset/metric; `CanonicalEvent` is keyed by asset. The point -> (asset, metric) step therefore has no SDK home today. |
| Runner | `connectors/runner` is bearer-token/reference-only and cannot host this connector (known, documented in `DESIGN.md`). Delivery stays a connector CLI for T3. |

Difference from the previous session's notes: none material. The pasted brief's "T3 progress notes" do not exist; the only prior note is the compatibility gate doc, whose facts I re-checked against code (ingest rules, catalogue, connector allowlist).

## 2. Architecture and data flow

```
EBO EWS ──GetValues/GetHistory/GetAlarmEvents (read-only)──► ews client (allowlist, caps, breaker)
                                                               │ raw EwsReading / EwsHistoryRow / EwsAlarm (typed, no ids in logs)
                                                               ▼
                         site mapping (connector-side file, approved per site, digest-pinned)
                                                               │ only explicitly mapped points / alarm sources pass
                                                               ▼
                         normalizer: unit conversion, UTC, quality, event type, deterministic ids
                                                               ├──► retrieval evidence (technical; local file; NOT an attestation)
                                                               ▼
                         batch builder (ingest 1.0)  ──HTTPS + bearer──►  POST /api/v1/ingest/batches   (existing door)
                                                                              │ Core validates, resolves identity, stores, dedups
                                                                              ▼
                                                      telemetry_records / event_records ──► canonical analytics (unchanged)
Inventory (inventory/1.1) stays on its own route and tables; it is an input to mapping review only.
```

Rules enforced by construction: connector imports nothing from `app/` and `app/` imports nothing from the connector (existing `test_box_boundaries` rules `CORE-CONNECTORS`, `CONNECTORS-APP`); the only write path to Core is the HTTP ingest route; no SQL anywhere in the connector; no competing pipeline (a thin batch builder, the same wire format and endpoint the reference connector uses).

### Components (all under `connectors/ebo_ews/`)
- `client.py` (extend): phase-gated allowlist. `READ_PHASE2 = {GetValues, GetHistory, GetAlarmEvents}` enabled only when the caller passes an explicit `operations` set; default stays the four discovery operations. Request builders follow the WSDL signature at call time and refuse to guess (existing `build_kwargs` style). New typed results: `EwsReading(id, value, state, timestamp?)`, `EwsHistoryRow(id, timestamp, value, state)`, `EwsAlarm(...)`. Exact fields filled in after WSDL verification.
- `mapping.py` (new): load/validate the site mapping file (section 4); compute and check the approval digest; produce `MappingGaps`.
- `normalize.py` (new): pure functions, no I/O: value/unit/time/quality -> Core record dicts; drop-and-count reasons.
- `operational.py` (new): orchestration: bounded paged reads, window slicing for history, checkpoints, `RetrievalEvidence`, batch assembly (<= 1000 records per batch, `delivery_mode` LIVE for values, BACKFILL for history).
- `manifest.json`: capabilities added only when each is implemented. Candidate names `current.values`, `history.telemetry`, `history.events`; Core's `KNOWN_CAPABILITIES` only knows `history.events` (gap #1 in `DESIGN.md`), so naming needs a product decision.
- `__main__.py`: new subcommands `read-values`, `read-history`, `read-alarms`, `mapping-gaps`, `mapping-check`, each with `--dry-run` (normalize and validate, send nothing to Core) and hard caps.

## 3. Read operations (decision 1)

| Operation | Purpose | Boundaries |
|---|---|---|
| `GetValues` | current value, state, (timestamp if EBO supplies one) for explicitly mapped value items | ids batched (default 20, same as `ITEM_BATCH`); per-id errors (`INVALID_ID`, `TIMEOUT`) recorded, never fatal |
| `GetHistory` | trend rows for mapped history items over a bounded UTC window | window slice <= 24 h, row cap per request, `MoreDataRef` paging with the existing 50-follow-up and repeat-reference guards; window limited by Core's 90-day back-date |
| `GetAlarmEvents` | alarm/event records for explicitly mapped alarm sources | bounded window, row cap, same paging guards |

Never sent (unchanged): `SetValues, ForceValues, UnforceValues, AcknowledgeAlarmEvents, Subscribe, GetNotification, Renew, Unsubscribe, GetUpdatedAlarmEvents`; `GetAlarmHistory` is not part of this phase (not approved).

## 4. Mapping contract (decision 2) — connector-side, explicit, per site

File `mappings/<site>.json` (path by config; default out of git because it holds real ids; a redacted example is committed).

```json
{
  "format": "ebo-ews-site-mapping/1",
  "source_code": "EBO-LAB",            // exact Core data_sources.source_code
  "building_code": "…",
  "origin": "lab | live",              // lab data may only use a lab source_code
  "inventory_snapshot_ref": "<snapshot id or digest the points were reviewed against>",
  "points": [ { "point_external_id": "<exact EBO id>", "asset_external_id": "<id of the Core-mapped asset>",
                "metric_code": "temperature", "source_unit": "degF", "conversion": "degF_to_C",
                "quality_rules": { "<EBO state token>": "GOOD|UNCERTAIN|BAD" } } ],
  "alarm_sources": [ { "alarm_source_id": "<exact EBO id>", "asset_external_id": "…",
                       "event_type": "hvac_fault", "severity_map": { "<EBO priority token>": "WARNING" },
                       "clear_event_type": "hvac_recovered" } ],
  "review": { "status": "draft|approved", "approved_by": "…", "approved_at": "…Z", "approved_digest": "sha256 of canonical content" }
}
```

Loader rules (all fail closed, each with a test):
1. Ids match exactly; no globbing, no regex, no name matching. A point not listed is never sent (counted as `unmapped`).
2. `review.status` must be `approved` and `approved_digest` must equal the recomputed digest, otherwise live sending is refused (`--dry-run` still works). Any edit invalidates approval.
3. Every `point_external_id` must exist in the referenced inventory snapshot, with `data_type` numeric (`float`/`integer`) for telemetry. Boolean/enum/string points are not telemetry and are rejected, not coerced.
4. `conversion` is a name from a closed table (`identity`, `degF_to_C`, `kW_identity`, ...) and the table entry declares source and target unit; target must equal the metric's canonical unit. Unknown unit or conversion = refuse.
5. One (asset, metric_code) may have exactly one point (the Core natural key has no point dimension).
6. `event_type` is checked against a connector-side deny list: `offline_start, offline_end, link_down, link_up, camera_offline, camera_online` are refused for EBO (decision 3). Unknown to Core -> Core rejects `UNKNOWN_EVENT_TYPE`; the loader cannot see the Core catalogue, so `--dry-run` reports Core rejections from a real (lab) ingest only after separate approval.
7. A `lab` mapping cannot reuse a `live` source_code and vice versa (lab evidence stays separate from live).

Quality: only an explicit `quality_rules` entry yields GOOD/UNCERTAIN/BAD. An unlisted EBO state drops the record (counted `quality_unmapped`); the SDK default `UNKNOWN` and any default-GOOD are never used (Core rejects UNKNOWN).

## 5. Normalization table (EBO -> Core ingest 1.0)

| EBO field | Core field | Rule | Status |
|---|---|---|---|
| GetValues/GetHistory item value (numeric) | telemetry `value` | finite number after declared conversion; non-numeric dropped | shape unverified |
| item unit (raw) | `unit` | must equal `metric_types.unit` after conversion; raw unit kept in `source_metadata.source_unit` | unit strings seen locally only for 30 of 805 points |
| item id | mapping lookup -> `asset.external_id` + `metric_code`; raw id in `source_metadata.point_id` | exact | explicit mapping required |
| timestamp | `observed_at` | RFC 3339 UTC `Z`; EBO zone/format unknown until probed; if GetValues carries no timestamp see Q1 | **unknown** |
| state / quality | `quality` | explicit `quality_rules` only | **unknown vocabulary** |
| alarm id/occurrence | `source_event_id` | EBO event id if stable and <=128 chars, else sha256 of (source, alarm source id, observed_at, transition), deterministic across retries | **unknown** |
| alarm source | `asset.external_id` | explicit `alarm_sources` entry | explicit |
| alarm transition (raised/cleared) | `event_type` / `clear_event_type` | per mapping only | explicit |
| alarm priority/severity | `severity` | `severity_map`; unmapped -> record dropped (counted), no default | explicit |
| alarm text | `details.message` (<= 500) | truncated explicitly, flagged | shape unknown |
| offline_start / offline_end | none | unsupported for EBO (decision 3); no `link_down/up` mapping | unsupported |
| doors | `door_opened` / `door_forced` exist in the Core catalogue (migration 014), but nothing shows EBO exposes door events; a rule needs a verified EBO door alarm source first | not planned |

Inventory metadata (assets, hierarchy, point names, units, enums) never enters a telemetry/event record except as `source_metadata` audit fields. Absence of a value is absence of a record.

## 6. Technical retrieval evidence vs coverage attestation (decision 5)

`RetrievalEvidence` is a connector-local JSON written per run: operation, window, page counts, per-id error counts by code, `more_data_complete` flag, records read / mapped / dropped by reason, batch ids sent and Core outcomes. It states facts about what was fetched. It carries no `attested`, `complete` or `coverage` claim for analytics and is never posted to a coverage/attestation endpoint (none is called or built). Coverage remains an operator-attested statement made through a separate process; the analytics `COMPLETION_NOT_CONFIRMED` behaviour is unchanged. Test: a run with every page retrieved and zero errors still produces no attestation artifact.

## 7. Unmapped inventory listing — proposal only (decision 4)

Read-only, two layers, neither implemented now:
1. Connector side (offline, no EBO call): `mapping-gaps` compares the latest inventory snapshot to the site mapping and reports counts by asset (assets with no mapped points, numeric points without a mapping, mapped points absent from the snapshot). Output to a local 0600 file; terminal shows counts only.
2. Core side (deferred phase): a read endpoint over `inventory_*` joined to `asset_external_ids` returning discovered-but-unmapped assets/points, with its own RBAC permission and scope checks. Needs a separate approved ticket (permission name, response model, `PERMISSION_COVERAGE.md` and characterisation-golden updates). Not started.

## 8. Test plan (synthetic only, no EBO contact)

All fixtures are hand-written, EBO-shaped, contain no real ids or names, and live under `tests/fixtures/ebo_ews/`. Shapes for the three new operations are written only after the WSDL is verified; until then fixtures are marked `shape: assumed` and the tests that depend on them are marked so.

| Area | Test (file) | Proves |
|---|---|---|
| Allowlist | `test_ebo_ews_operational_client.py` | default allowlist unchanged (4 ops); 3 new ops need explicit enablement; every forbidden op, and `GetAlarmHistory`, refused before transport; auth breaker still trips once |
| Parsing | same | values / history rows / alarms parse; per-id `TIMEOUT`/`INVALID_ID` captured; paging follows `MoreDataRef`, stops on repeat or >50 follow-ups, marks incomplete |
| Mapping | `test_ebo_site_mapping.py` | exact-id only; name-similar id not mapped; digest mismatch refuses live send; non-numeric point rejected; duplicate (asset, metric) rejected; unit/conversion mismatch rejected; lab/live source crossover rejected; offline event types rejected |
| Normalization | `test_ebo_normalize.py` | unit conversion; UTC `Z`; naive/offset times rejected or converted per declared zone; NaN/inf dropped; unmapped quality dropped, never GOOD; deterministic `source_event_id` stable across reruns |
| Batch | `test_ebo_batch.py` | valid ingest 1.0 envelope; <=1000 records; LIVE vs BACKFILL; no inventory fields leak as facts; passes the repo's ingest validators on fake Core |
| Evidence/attestation | `test_ebo_retrieval_evidence.py` | complete clean run emits evidence but no attestation artifact |
| Boundaries | existing `test_box_boundaries.py` | no Core import of connector and vice versa; no SQL in connector |
| Core compat | extend `tests/integration/test_ebo_core_compat.py` | mapped synthetic telemetry/alarm batch ingests on the disposable Postgres; unmapped point never reaches Core; offline events absent |
| Regression | existing suites | 266 baseline tests stay green |

Results so far: baseline only (section 1). No new tests exist because no code is authorized or written.

## 9. Files proposed (not yet modified)

Modify: `connectors/ebo_ews/client.py`, `connectors/ebo_ews/__main__.py`, `connectors/ebo_ews/manifest.json` (when implemented), `connectors/ebo_ews/DESIGN.md`/`README.md`, `tests/integration/test_ebo_core_compat.py`.
Create: `connectors/ebo_ews/{mapping,normalize,operational}.py`, `tests/fixtures/ebo_ews/*`, the six unit-test files above, `docs/plans/specs/ebo-operational/mappings.example.json`.
Explicitly not touched: anything under `app/`, `db/migrations/`, `frontend/`, `graphify-out/`, analytics semantics, `connectors/sdk` (SDK additions, e.g. a shared point-mapped reading type or batch builder, are listed as a question, not assumed).
Created this session: this spec and `live-probe-plan.md` only.

## 10. Unresolved questions

1. **Timestamp for GetValues.** If EBO returns no sample time, `observed_at` would have to be the connector's read time (`source_metadata.time_basis = "connector_read"`). That is a semantic choice about evidence; needs your decision after the probe shows what EBO returns.
2. **WSDL.** Supply the saved WSDL (or an `wsdl-shape` dump including the three operations) so shapes are not guessed, or approve the single WSDL GET in the probe plan.
3. **SDK home for point -> (asset, metric).** Keep connector-local (recommended, smallest) or add a shared type/batch builder to `connectors/sdk` (touches a shared contract; needs approval).
4. **Capability names** for the manifest vs Core's `KNOWN_CAPABILITIES` (product decision).
5. **Which assets/points the first mapping covers** and who approves it (named approver for the `review` block).
6. **EBO alarm semantics** (ack states, priority vocabulary, whether door events exist) — answered only by a live read.
7. **Source registration:** a separate lab `source_code` and API key must exist in Core before any Core-bound run; not created here.
8. **Runner hosting** remains out of scope (CLI only).
9. Housekeeping: stray files in the repo root (`after.txt`, `before.txt`, `backup_insight_before_017.dump`, `step3_login.patch`) are untracked and unrelated; left untouched.
