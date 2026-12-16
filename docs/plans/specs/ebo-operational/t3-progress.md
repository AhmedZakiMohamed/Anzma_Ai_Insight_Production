# T3 progress and handoff — EBO operational data connector

Written 2026-12-14. Updated later the same day: connector-side code (mapping, normalize, batch, evidence, probe-only code) written and unit-tested; SOAP shapes for the three operations still blocked on the WSDL; NO LIVE EBO REQUEST MADE.

## Strict rule
**No live EBO request of any kind (SOAP, WSDL GET, probe) without a separate, explicit approval from Ahmed Zaki for that specific run.** Approving the design, the probe plan or the probe code is not approval to run it.

## Approved decisions
Approved by the owner (T3 brief, 2026-12-14); not to be re-asked:
1. Design read-only support for `GetValues`, `GetHistory`, `GetAlarmEvents`.
2. Point-to-metric mapping is connector-side and configuration-driven, explicitly reviewed and approved per site. Never inferred from point names.
3. EBO offline analytics stays unsupported until real device-availability semantics are established. No `offline_start/offline_end` -> `link_down/link_up` mapping without evidence.
4. Unmapped-inventory listing: design a read-only proposal only. Core RBAC permission and read API are deferred to a separate approved phase.
5. Technical retrieval evidence is separate from coverage attestation. A fully successful retrieval never creates an attestation; coverage stays operator-attested.
6. The T2 case-sensitive `source_code` comparison fix stays.
The nine earlier T2 decisions remain approved and unchanged.

Latest ownership changes (owner, this session):
- **Ahmed Zaki alone** prepares, validates, reviews and approves the Site Mapping (the `review` block's approver is Ahmed Zaki; no one else, and no agent, approves a mapping).
- **Ahmed Zaki owns Lab source and API key provisioning** in Core. Nothing here creates a source or key.

Architecture rules in force: Core never imports connectors; connectors never write Core tables; operational data uses the existing ingest 1.0 route (`POST /api/v1/ingest/batches`); inventory stays separate from telemetry/events/history; no second pipeline; no unrestricted SQL; no changes to canonical analytics semantics without approval.

## Documents and status
| Document | Status |
|---|---|
| `docs/plans/specs/ebo-operational/spec.md` | Design, complete, awaiting owner review. Architecture, mapping contract, normalization table, test plan, proposed files, open questions. |
| `docs/plans/specs/ebo-operational/live-probe-plan.md` | **Not approved, not run.** Max 6 SOAP requests (+1 optional WSDL GET), sequential, 30 s timeout, one timeout-only retry, no paging, stop conditions and sensitive-data rules. |
| `docs/plans/specs/ebo-inventory/ebo-core-compatibility-gate.md` | T2 gate result (inventory compatible; end-to-end pipeline missing). |

## Implemented vs not
- **Implemented (uncommitted, earlier sessions):** discovery connector `connectors/ebo_ews/` (allowlist of 4 read operations), T2 `inventory/1.1`, migration `025_inventory_snapshots.sql`, ingest route and inventory state endpoint, compatibility tests.
- **Implemented this session:** the three docs above only.
- **Not implemented:** `GetValues/GetHistory/GetAlarmEvents` in the client (still refused by the allowlist), site-mapping loader, normalizer, batch builder, probe mode, `mapping-gaps`, manifest capabilities, fixtures, any new tests, Core-side unmapped listing, any attestation writer.
- **Tests:** baseline 266 passed, 1 skipped (`tests/unit -k "ebo or inventory or box_boundaries"`), run from a scratch venv because the project `.venv` has no pytest.

## WSDL blocker and available evidence
- No `.wsdl`/`.xsd` file exists on this machine. `wsdl-shape` only describes the 4 discovery operations and its output was not saved, so request/response shapes for the 3 new operations are **unverified and must not be guessed**.
- Evidence available locally (gitignored, `local_out/`): `discovery.json` and diagnostics files (26 assets, 805 points: 430 boolean, 185 integer, 172 float, 16 string, 2 datetime; 30 points with a unit; 117 alarm items, 1 history item skipped; 68 TIMEOUT and 24 INVALID_REFERENCE errors), plus probe and identity-check results from T0.
- Unblock by either: Ahmed supplies the saved WSDL (preferred), or separately approves the single `GET <endpoint>?wsdl` described in the probe plan.

## Exact next steps
1. Ahmed reviews `spec.md` and `live-probe-plan.md` and answers the open questions: WSDL path; timestamp rule if `GetValues` has no sample time; SDK home for point -> (asset, metric) (recommended: connector-local); manifest capability names; first-mapping scope.
2. With the WSDL, write fixtures and request builders from the verified shapes (until then, fixtures are marked `shape: assumed`).
3. Implement, test-first with synthetic fixtures, no EBO contact: `mapping.py` (loader, digest approval check, deny list for offline event types, lab/live separation), `normalize.py`, then client allowlist extension (3 operations only behind explicit enablement; default stays 4), `operational.py`, batch builder, retrieval evidence, `mapping-gaps` (offline), CLI `--dry-run`.
4. Separate approval -> probe-only code, then a separate approval for each live probe run (ordinals chosen by Ahmed).
5. Ahmed provisions the lab source and API key, and prepares and approves the first site mapping; only then a Core-bound lab ingest (disposable Postgres first).
6. Deferred, needs its own approval: Core unmapped-inventory read API and RBAC permission; EBO offline semantics; attestation writer.

## Git state (at writing)
Branch `main`, last commit `f59818e`; 234 uncommitted entries (T2, gate, frontend, chat, docs) all untouched; nothing committed or pushed. Do not commit, push, reset or overwrite without explicit authorization. Exclude `graphify-out/` from unrelated changes. Unrelated untracked root files (`after.txt`, `before.txt`, `after_insight.txt`, `before_insight.txt`, `backup_insight_before_017.dump`, `step3_login.patch`) are left as they are.

## Update (implementation session, 2026-12-14)
Implemented, synthetic tests only, no EBO contact: `mapping.py`, `readings.py`, `normalize.py`, `batch.py`, `evidence.py`, `ops_request.py`,
`ops_probe.py`, client phase gate (`extra_operations`, `VERIFIED_PHASE2_SHAPES` empty), offline `wsdl-shape --wsdl-file`, CLI `mapping-check`,
`mapping-gaps`, `ops-probe` (dry run), `mappings.example.json`, `tests/unit/test_ebo_{site_mapping,normalize,ops_probe}.py`,
`tests/fixtures/ebo_ews/synthetic.py`, and test 7 in `tests/integration/test_ebo_core_compat.py`. See `connectors/ebo_ews/DESIGN.md` section 8.
Still blocked: WSDL (no saved file anywhere on this machine); request builders and parsers for the three operations; Lab source and key
(no source exists in the local Core; the supported tool is `scripts/ingestion_admin.py create-source`, which prints the key once and cannot
restrict scopes). Next: Ahmed saves the WSDL, runs `wsdl-shape --wsdl-file`, reviews shapes; Ahmed provisions the Lab source/key.

## Update (WSDL verified, 2026-12-14)
Lab WSDL fetched once by Ahmed and saved to gitignored `local_out/ebo_p5000.wsdl`; `wsdl-shape --wsdl-file` run offline. Request builders and
response parsers written in `connectors/ebo_ews/wire.py` (pure), gate `VERIFIED_PHASE2_SHAPES` opened for the three operations, tests in
`tests/unit/test_ebo_wire.py`. Details and open semantics: `connectors/ebo_ews/DESIGN.md` section 9. **No probe executed; execution still
needs Ahmed's separate approval, and he should first decide on the GetAlarmEvents no-window/no-filter gap.** Not done: normalize wiring of
the parsers into a runner, capability names in the manifest, Lab provisioning.

## Update (offline pipeline, 2026-12-14)
`connectors/ebo_ews/pipeline.py` closes wire -> readings -> normalize -> mapping -> batch -> evidence offline (DESIGN.md section 10). GetAlarmEvents
now requires an explicit non-empty `AlarmFilter` and an explicit `AlarmTimePolicy` (both Ahmed's decisions, no defaults). Nothing sent anywhere.
Still open: EBO semantics (timestamp meaning, State vocabulary, alarm vocabulary, empty-filter behaviour), Lab source/key, runner/CLI that
feeds real responses, manifest capabilities.

## Update (T4.1 offline runner, 2026-12-14)
`connectors/ebo_ews/runner.py` and CLI `ops-process` process saved GetValues/GetHistory response files through the approved mapping and the pipeline, writing
local 0600 outputs (batches NOT SENT, records, evidence, hashed run summary); dry run is the default; GetAlarmEvents refused. DESIGN.md section 11,
tests `tests/unit/test_ebo_runner.py`. No EBO, Core, key, manifest or database contact. Also fixed a latent probe-file crash on datetime values.
Not complete: no real EBO response exists yet, semantics open (timestamp meaning, State vocabulary), no Lab source/key, no approved mapping, raw SOAP XML input not supported.

## Update (saved WSDL at run time, 2026-12-14)
The client can load the saved WSDL from disk (`wsdl_file`); `ops-probe --execute` requires `--wsdl-file`, so the first GetValues probe needs no `?wsdl` fetch.
No probe has been executed. See DESIGN.md section 11a.

## Update (history-item recovery prepared, 2026-12-14)
`recover-history` (DESIGN.md section 12) can, after separate approval, recover the one history item of discovery request ordinal 12 with a single GetContainerItems
request for the five ledger containers. Dry run only so far; nothing sent. The result would hold Id, Unit and ValueItemId locally; it is not a mapping.

## Update (history-only probe mode, 2026-12-14)
`ops-probe --history-from-recovery` (DESIGN.md section 13): one GetHistory request, one-hour window, recovered history item only. Dry run verified; NOT executed.

## Update (history binding pilot, 2026-12-14)
Implemented offline (DESIGN.md section 14): strict H (`03/`) -> V (`11/`) binding with SHA-256 pinning of the recovery file, pagination contradiction
(`MoreDataAvailable=false` + `MoreDataRef` is not "all pages"), requested window vs response range, unit lookup by V. For recovery format /1 the source
identity is operator-declared and the evidence says so. No EBO or Core request, no ingest, no mapping created or approved, MoreDataRef not followed,
no de-duplication (Core idempotency unverified). Still open for the first Core-compatible batch: an approved mapping keyed on V (Ahmed Zaki), a State
quality rule, the timestamp meaning, and the unit decision for `none`.

## Update (single-point GetValues probe prepared, 2026-12-14)
`ops-probe --single-value-index` (DESIGN.md section 15): one GetValues request for one inventory point. Dry run verified offline for the chiller CH_01
supply temperature point (inventory index 77, folder `chiller`, confirmed by Ahmed Zaki; index 532 is the `select` duplicate, not used). NOT executed; no EBO or Core request.

## Update (single-point probe timed out; transport trace added, 2026-12-14)
The single GetValues probe for the chiller CH_01 supply temperature (inventory index 77) timed out on both attempts (30.082 s and 30.006 s, no partial response, phase not
recorded). Added an offline transport trace (DESIGN.md section 16) so a later attempt records connect vs read timeout and per-exchange timing. No further live request made.

## Update (probe command: saved WSDL and trace, 2026-12-14)
The `probe` command now needs `--wsdl-file`, refuses an existing output file, and records the HTTP trace (DESIGN.md section 17). Prepared for the 68 timed-out subordinate servers: three single-id
probes (B001 Chiller, B001 Cooling Towers, B112_ETS), dry run only. NOT executed; it needs a separate explicit approval.

## Confirmed lab limitation and pause (2026-12-14, stated by Ahmed Zaki)
All devices in the restored EBO lab are disconnected because nobody is physically on site. This is expected and is NOT a connector or network fault. Live EBO probes are PAUSED.
No reconnection, EBO configuration change, value simulation or workaround is to be attempted.

**What is demonstrated (against the reachable P5000 server only):** authenticated digest EWS over TLS from the saved WSDL; GetContainerItems and GetItems discovery; GetValues
(`probe_values_1`, `_4`, `_5`: `ok`, 0.2 to 0.25 s); GetHistory (`probe_history_1`, `ok`, 0.34 s); transport trace separating connect timeouts, read timeouts and EBO-reported id timeouts.
**What is NOT validated:** any real operational value. Every point read returned `Value 0`, `State 0`, no `TimeStamp`; the 68 subordinate servers answer an immediate EBO-reported `TIMEOUT`
(4 tested individually in `probe1` and `probe3`, all 68 in three discovery runs). Units, State vocabulary and timestamp meaning therefore remain open and undecided.
Evidence kept unchanged: `local_out/diag/` (`probe_values_1..5`, `probe_history_1`, `history_item_recovery_1`, `probe1..3`, `errors_run1/2`).

**Ready for the next on-site test (no code change needed):** `ops-probe --single-value-index` (one GetValues, one point), `ops-probe --history-from-recovery`, `recover-history`, `probe --wsdl-file`,
`ops-process` with `--history-recovery --recovery-sha256`, transport trace in every result row. When site connectivity and live devices exist, resume with ONE bounded, read-only probe of ONE
confirmed operational point, with a fresh explicit approval, a new output file and the owner supplying the credentials. Still needed from Ahmed Zaki before a first Core-compatible batch: the point,
its asset, the declared unit, the State quality rule, the timestamp meaning, and an approved mapping. Nothing was sent to Core.

## Update (EBO scheduled sync job, step 1 of the direct-EWS plan, 2026-12-14)
Scheduled read-only `GetValues` sync implemented in the adapter only (`live.py`, `read_values`, `build_sync`; off unless `mapping_path`, `origin` and `source_code` are set; needs an
approved mapping). Offline-verified (38 tests, 22 mutation checks) and ACCEPTED by the owner as offline-verified. Details and limits: `ebo-sync-job-status.md`. Still open and NOT
decided: timestamp source (`GetValues` timestamp or `GetHistory`), the `State` to quality rule, the first point/asset/metric/unit, Core source and key, Docker/PostgreSQL authorization.
No EBO or Core request made. Real lab values carry `TimeStamp: null`, so this job would currently send nothing from that data.

## Decision (owner, 2026-12-14): GetHistory is the timestamp source
The first valid point will come from `GetHistory` rows (each row carries its own UTC `TimeStamp`), not from `GetValues` (items carried `TimeStamp: null`). Delivery is `BACKFILL`; freshness means the age of
the last trend sample, not a live value. The owner then approved an OFFLINE history sync job (single bound H->V pair, fake EWS invoker, no live contact): see `ebo-history-sync-status.md`.
Still open: State->quality rule, first point (needs a catalogue metric and a trend log), Core source/key, Docker/PostgreSQL authorization, window policy, budget relaxation, Core CONFLICT handling.


### Update (2026-12-14): offline history sync implemented, acceptance pending
`ebo-history-sync-status.md`: single bound H->V pair, one `GetHistory` request per run, BACKFILL, fake-invoker tests only. Offline-verified (full suite 2583 passed, 1 skipped; 20 mutations caught). No live EBO or Core contact. Awaiting owner acceptance; the open decisions listed above are unchanged.
