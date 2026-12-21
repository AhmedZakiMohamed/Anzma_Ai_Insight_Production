# EBO EWS connector, phase 1: design

Scope: lifecycle (`test_connection`, `health`) and asset/point discovery over EcoStruxure Web Services (EBO v6), strictly read-only. No readings, history, alarms or subscriptions (later phases). Nothing under `app/`, `frontend/` or `db/migrations/` was touched.

## 1. What was read first (and what it means here)

| Source | What this connector takes from it |
|---|---|
| `connectors/sdk/contracts.py`, `README.md` | `ConnectorManifest` (exactly the 10 fields, validated by `load_manifest`); `ConnectorLifecycle` = `manifest` + `test_connection()` + `health()`; `AssetDiscoveryConnector` = `discover_assets(*, cursor, limit)` + `discover_points(asset_external_id, *, cursor, limit)`; `Page(items: tuple, next_cursor, complete)`: `next_cursor` says "another page", `complete=False` says "the source coverage is incomplete", and callers must keep the incomplete signal across the whole read. UTC rule applies to event/telemetry timestamps only; discovery has none, but `ConnectionTest/ConnectorHealth.checked_at` is UTC `...Z` like the reference. |
| `connectors/reference_rest/*` | Naming (`anzma.reference-rest` -> `anzma.ebo-ews`), manifest style, `ConnectorError`-style fixed-text errors, `MANIFEST = load_manifest(Path(__file__).with_name("manifest.json"))`, the connector exposes `manifest` as a class attribute, bounded retries, stdlib-only runtime. Capability names are dotted `family.object` (`history.events`); the architecture lists `history.events, history.telemetry, current.state, live.events, ...`. Packaging: a Dockerfile copies `connectors/sdk` + the connector package; none is added here (see section 6). |
| `connectors/runner/service.py` | Today the runner imports only `ReferenceRESTConnector` and hard-codes `CONNECTOR_ID = "anzma.reference-rest"`; the one vendor call is `test_connection` with a bearer token. **It cannot load or invoke the EBO connector** (different auth, different config). See SDK gaps. |
| Tests | Reference tests live in `tests/unit/` (`test_connector_sdk_contracts.py`, `test_reference_rest_g1.py`, `test_connector_runner.py`). Box-boundary guard: `tests/unit/test_box_boundaries.py` scans `app/` and `connectors/`; rules `CORE-CONNECTORS` and `CONNECTORS-APP` mean this package imports nothing from `app/` and Core imports nothing from it. The EBO tests follow that layout: `tests/unit/test_ebo_ews.py`. |

## 2. Layout

```
connectors/ebo_ews/
  manifest.json   capabilities ["discovery.assets"], authentication_modes ["digest"]
  config.py       EboConfig (env), password repr=False
  client.py       EwsClient Protocol, error types, allowlist, ZeepEwsClient (zeep + requests, lazy), response parsers
  discovery.py    breadth-first walk, cursor, DiscoveryReport
  connector.py    EboEwsConnector (SDK lifecycle + AssetDiscoveryConnector)
  __main__.py     CLI: discover [--out] [--dry-run] [--max-nodes] [--max-depth]
  requirements.txt  zeep, requests  (NOT in the Core requirements)
```

## 3. Design decisions (as specified) and why

1. **Ids are opaque.** `external_id` is the full EWS id as received, prefix included. The only parsing is `discovery.parent_of` (id path minus last segment, prefix `00`) and `kind_of` (the 2-digit prefix). Why: EBO gives no parent or type field; the id is the only stable key, and rewriting it would break later phases (GetValues needs the exact id).
2. **Asset** = a container (folder, structure, device, mentaprogram, any other `00` type except graphic) that *directly* holds at least one value item. `graphic` containers are never expanded or reported. `asset_type` = the container's Type. `mentaprogram` assets carry `metadata {"kind": "program"}` so onboarding can exclude them by default. `parent_external_id` = nearest ancestor that is itself an asset, else `None` (so a non-asset folder is skipped over). `location` = names of all ancestors joined with `" / "` (root first, the asset itself excluded). Why: folders and structures often hold only other containers; reporting them as assets would flood onboarding with empty nodes.
3. **Point** = a value item (prefix `11` or `01`): `data_type` boolean->`boolean`, double->`float`, integer and long->`integer`, string->`string`, datetime->`datetime` (anything else->`"unknown"`, counted); `name` = Name; `unit` = `None` when the server says `none`; `metadata` = `{"description", "enum_id"}` only when present. Items with prefix `02` (alarm) and `03` (history) are counted as skipped, not points. Value/State/Writeable/Forceable are dropped at the parser: phase 1 carries no readings and no write hints.
4. **Completeness.** `Page.complete=False` when: a node or depth cap stopped the walk (`node_cap`, `depth_cap`); a container could not be listed (`container_timeout` after the single retry, `container_invalid` for INVALID_ID/INVALID_REFERENCE, `container_error` for anything else or an error we cannot attribute); MoreDataRef paging was cut (`paging_cut`: more than 50 follow-ups or a repeated reference). The reasons are counted in `DiscoveryReport`, shown in `health().message` (status `DEGRADED`, code `DISCOVERY_INCOMPLETE`) and never contain ids or names. Incompleteness is **cumulative across slices of one walk** (carried inside the cursor), so a later page can never claim more than an earlier one proved.
5. **Cursor.** `next_cursor` is `base64url(zlib(json))` of the breadth-first frontier (id, name, type, depth, nearest asset ancestor, location per entry) plus the node counter and the reason counters. Hard bounds: 16,384 characters encoded, 1 MiB inflated, 20,000 entries. A malformed, tampered, oversized or schema-invalid cursor raises `InvalidCursor("cursor is malformed")` before any request. Points use a separate tiny `{"v":1,"o":offset}` cursor. A cap does **not** return a `next_cursor` (a resumed walk would hit the same cap forever); the frontier is exposed as `DiscoveryReport.resume_cursor` for a caller that raises the cap.
6. **Auth circuit breaker.** The first HTTP 401/403 raises `AuthenticationFailed`; the client and the connector stay tripped (no further SOAP or HTTP calls) until a new object is built from new configuration. Auth failures are never retried; the digest challenge/response handshake of one attempt is the only credentialed exchange. Verified against a local server: wrong password -> one failed attempt, then zero further requests.
7. **No secrets or names in errors/logs; no I/O at import.** All error texts are fixed strings. Logs carry counts and shapes. `EboConfig`, `ZeepEwsClient` and `EboEwsConnector` have hidden or redacted `repr`; exceptions raised by libraries are never echoed (their text can contain URLs). zeep/requests are imported inside `_invoke_zeep` only (a test proves `import connectors.ebo_ews.connector` loads neither).

## 4. Read-only enforcement

`ZeepEwsClient._send` is the single function that sends SOAP. It checks `ALLOWED_OPERATIONS = {GetWebServiceInformation, GetContainerItems, GetItems, GetEnums}` first and raises `OperationNotAllowed` otherwise, so SetValues, ForceValues, UnforceValues, AcknowledgeAlarmEvents, Subscribe, GetNotification, Renew, Unsubscribe, GetUpdatedAlarmEvents (and the later-phase reads, GetValues etc.) cannot be sent. Tests prove every forbidden name is refused *before* the transport is reached and that exactly four names pass. `GetEnums` is allowlisted and implemented on the client but **not called** by phase 1 (only `enum_id` is reported).

## 5. Other decisions I made (not in the brief; please confirm)

- **Children are attributed to parents from their own ids**, not from the response nesting, because the response shape is not fully known (see risks). A returned item whose derived parent was not requested is counted as `skipped.unattributed`.
- **Root container type.** The root's own type is not listed anywhere; if it holds values directly it is reported with `asset_type "server"`.
- **Node count** = every item returned by container listings (containers + value items + others). This matches "about 330 containers and 600 value items at 1000 nodes".
- **Point detail failure** (GetItems per-id TIMEOUT after one retry, or missing): the point is still emitted from its listing (id, name, type) and the page is marked incomplete with reason `point_detail_missing`.
- **Soft page limit.** A slice returns at most `limit` assets except when the frontier cannot yet be encoded within the cursor bound; the walk then continues until it fits (wide BFS levels).
- **Defaults** where the brief gave none: `EBO_MAX_NODES=5000`, `EBO_MAX_DEPTH=20`, `EBO_REQUEST_DELAY=0`, request timeout 30 s (EBO outliers reach 20 s), GetItems batch 20 ids (constant `ITEM_BATCH`), at most 50 MoreDataRef follow-ups per request.
- **HTTPS required** outside loopback (same rule as the reference connector); `EBO_VERIFY_TLS=false` is the explicit opt-out for self-signed lab servers.
- **Capability name `discovery.assets`.** No name for asset/point discovery exists in the architecture's capability list (see SDK gaps).
- **Digest only** (`authentication_modes ["digest"]`), implemented in `digest.py`: strict RFC 7616 `algorithm=SHA-256`, `qop=auth`; MD5, `-sess`, `auth-int`, `userhash=true` and every other scheme are refused with no fallback (a refused challenge sends no credentials). The accepted nonce is reused with an incrementing `nc`; only a `stale=true` 401 gets one fresh-nonce retry, any other 401 after credentials were sent trips the breaker. **Nonce refresh rules** (`Sha256DigestAuth`): a 401 that follows our Authorization header is retried **at most once**, and only if (a) the server says `stale=true` (RFC 7616), or (b) the request reused a nonce (`nc` > 1), this account was already accepted earlier, and the server now offers a different, valid SHA-256 challenge from the pinned origin (a nonce that expired without `stale`). A rejected fresh nonce, the same nonce again, or credentials never accepted are never retried. Every (nonce, nc) pair is issued once under a lock, and `ZeepEwsClient` runs one EWS exchange at a time (a per-client lock), so counts also arrive in order and EBO is never hit in parallel by one client. **Credentials:** use a dedicated, least-privilege EBO account that can read the EWS data and nothing else (no write, no administration); the connector's read-only allowlist and the EWS server's Value Write Mode = ReadOnly are safeguards, not a substitute for a read-only account. environment proxies are ignored (`trust_env=False`) so credentials go only to the configured host.
- The CLI refuses to print ids/names: it prints only integers and server type names that pass `[a-z0-9_]{1,32}` (anything else is shown as `other`); the host is shown as `<host>`; the output file is created with mode 0600.

## 6. SDK / platform gaps found (nothing was changed)

1. **No registered capability name for discovery.** The manifest needs one; `discovery.assets` is a guess in the style of `history.events`. Core's `KNOWN_CAPABILITIES` (`app/api/connector_setup_api.py:37`) contains only `history.events`, so Core will not recognise it until a product decision names it.
2. **The runner cannot host this connector.** `connectors/runner/service.py` is bearer-token and reference-only (`CONNECTOR_ID`), takes `{connector_id, endpoint_url, bearer_token}`, resolves the host and applies SSRF checks. Digest username/password, a TLS-verify switch and an `EboConfig` do not fit. Phase 1 therefore ships a CLI only; wiring into the runner (and a Dockerfile, which would need zeep/requests) is a later decision.
3. **`ConnectorManifest.freshness_model`** has no documented vocabulary; `discovery_snapshot` was chosen. `supported_domains` likewise (`building_management`).
4. **`Page` has no field for "why incomplete"**; the reasons live in `DiscoveryReport` / `health().message`, outside the SDK type.
5. `ConnectorLifecycle` has no notion of a tripped/needs-reconfiguration state beyond `ConnectorHealth.status`; the breaker maps to `DISCONNECTED` + `AUTHENTICATION_FAILED`.

## 7. Known unknowns and risks

- **Request/response shapes now follow the live WSDL** (structure dump of the lab server, 2026-12-13): `GetContainerItemsIds/Id[]`, `GetContainerItemsParameter/MoreDataRef`, `GetItemsIds`, `GetEnumIds` (not `GetEnumsIds`), `@version`, optional `@metadata` (left unset); responses carry `<Op>Status{MoreDataAvailable, MoreDataRef}`, `<Op>ErrorResults/ErrorResult{Id, Message}` and `<Op>Items`, with GetContainerItems children nested under `ContainerItem/Items/{ContainerItems, ValueItems, HistoryItems, AlarmItems}`. Still assumed: the wording of `ErrorResult.Message` (a known code such as TIMEOUT / INVALID_ID is searched for in it; anything else becomes `UNKNOWN`, never stored). Operations are built from the WSDL's own signature at call time and refuse to guess when a type is not one they can fill.
- **Root discovery** relies on `GetWebServiceInformationSystem.{Name, Id}` (present in the live WSDL); with `EBO_ROOT_ID` set it is bypassed (recommended for the first run).
- **zeep builds the first SOAP binding** it finds in the WSDL (`next(iter(client.wsdl.bindings))`) and overrides its address. If the WSDL has several bindings, the choice may need to be explicit.
- **Redirects** are never followed: a session response hook (`refuse_redirect`) raises on any 3xx, so a login never travels to another host. The Digest object is also pinned to the configured origin (scheme, host, port): it refuses to build a header for, or to answer a challenge from, any other origin (covered by tests).
- A walk with `container_batch=5` and ~330 containers is roughly 70-100 listing requests plus one GetItems request per 20 values per asset; at 0.3 s typical that is minutes, with 20 s outliers.

## 8. T3 operational data (code written, nothing live; status 2026-12-14)

Design: `docs/plans/specs/ebo-operational/spec.md`; probe plan: `docs/plans/specs/ebo-operational/live-probe-plan.md`.

**Implemented and unit-tested with synthetic data (no EBO contact):** `mapping.py` (site mapping: exact ids, closed conversion table,
digest-pinned approval by the one named approver, lab/live origin binding, offline event-type deny list, inventory cross-check,
`mapping-gaps` counts), `readings.py` (the connector's own reading types, not EBO's wire format), `normalize.py` (values, history,
alarms to ingest 1.0 records with drop-and-count), `batch.py` (ingest 1.0 envelopes, <= 1000 records), `evidence.py` (technical
retrieval evidence; never an attestation), `ops_request.py` + `ops_probe.py` (probe-only code: request construction/validation
separated from execution, plan budgets, stop conditions, local 0600 output under `local_out/`), phase-gated client allowlist.

**Not implemented, blocked on the WSDL:** the SOAP request builders and response parsers for `GetValues`, `GetHistory`,
`GetAlarmEvents`. No `.wsdl`/`.xsd` exists on this machine, so `VERIFIED_PHASE2_SHAPES` is empty and the client refuses all three
operations before loading a WSDL or touching the network (`EwsSchemaMismatch`). Unblock: save the WSDL, run
`python -m connectors.ebo_ews wsdl-shape --wsdl-file <saved.wsdl>` (offline; the transport refuses every network access), review
the three operations, then add the verified shapes and fixtures. Nothing guesses them.

**Timestamp rule.** `observed_at` is EBO's own sample time converted to UTC (the Core contract's meaning: when the measurement was
taken at the source). If `GetValues` carries no sample time the reading is dropped as `timestamp_unavailable`: the connector's
retrieval time is never substituted, `retrieved_at` is recorded separately (retrieval evidence and `source_metadata`), and nothing is
sent to Core until the timestamp semantics are verified. A time without a zone is dropped as `timestamp_zone_unknown`.

**Capability names (manifest).** Existing conventions: dotted lowercase `<domain>.<thing>` (`discovery.assets`, `history.events`).
Proposed: `telemetry.current_values`, `telemetry.history`, `history.events`. They are NOT added to `manifest.json` yet: a capability is
advertised only when it is implemented, and all three are blocked on the WSDL. Core's `KNOWN_CAPABILITIES` (`app/api/connector_setup_api.py`)
lists only `history.events`; it filters what the setup API reports for the reference connector and is not changed here.

**Offline analytics stays unsupported.** `offline_start/offline_end` are never mapped to `link_down/link_up`; EBO events are never
mapped to camera availability events; the mapping loader refuses all six availability event types.

**Mapping ownership.** Ahmed Zaki alone prepares, validates, reviews and approves the Site Mapping and every later change (the loader
accepts only that name in `review.approved_by`, bound to the content digest). Ahmed also owns Lab source and API key provisioning.

**Lab and live.** A mapping carries one `origin` (`lab_restored_backup` | `live_customer_site`) and one `source_code`; both are inside
the approval digest, `require_origin` refuses a mismatch, and the inventory cross-check refuses a snapshot of a different origin. Use a
dedicated Lab source and key; never a Live credential. No sender is implemented: delivery to Core is a separate step after the Lab
source and key are provisioned and verified.

## 9. Verified shapes and the wire module (2026-12-14)

Source: the lab (P5000 restored backup) WSDL saved to the gitignored `local_out/ebo_p5000.wsdl` (sha256 `2fc70807b10ef2f8723c07258b0c0953b5e26f2e757e155c0e322ec96b3ed354`, 123,932 bytes), read with
`wsdl-shape --wsdl-file` and serialised offline through zeep. `wire.py` is pure (no network): `request_kwargs(OpsRequest)` and
`parse_values` / `parse_history` / `parse_alarms`, producing the internal `EwsReading` / `EwsHistoryRow` / `EwsAlarm`.
`VERIFIED_PHASE2_SHAPES` now names the three operations, so a client built with `extra_operations` can send them; nothing does so
until an explicit `ops-probe --execute`, which still needs Ahmed Zaki's separate approval.

Verified by the WSDL: GetValues returns `ValueItem{Id, State:int, Value:string, TimeStamp:dateTime}` and `ErrorResult{Id, Message}`;
GetHistory takes one `Id` plus `TimeFrom/TimeTo` and pages by `MoreDataRef`; GetAlarmEvents returns `AlarmEvent{ID, SourceID,
TimeStampOccurrence, TimeStampTransition, Priority:int, State:int, Type, Message}`. `GetAlarmEventsParameter` and
`GetAlarmEventsFilter` are REQUIRED request elements (every field inside is optional), so both are sent empty.

Differences from the probe plan, for Ahmed's decision BEFORE any execution:
- GetAlarmEvents has **no time window and no source filter** (only priority range and types). The plan's "24 h window / row cap" cannot
  be sent; an empty filter may return every stored event (size bounded only by the 2 MiB response cap, after receipt).
- GetHistory has **no row-limit** parameter; `max_rows` is not sent. The 1-hour window is.
Still NOT established by the WSDL (needs documentation or an approved probe): whether `TimeStamp` is the sample time and its zone;
the `State` integer vocabulary and its GOOD/UNCERTAIN/BAD mapping; `Value` text for booleans/enums; which alarm timestamp is the
event time (`parse_alarms` takes `occurred_at_from` with no default); alarm `State`/`Type`/`Priority` vocabularies; what an empty filter returns.
A numeric-looking `Value` text becomes a float; other text stays text and is dropped as `value_not_numeric`.
Tests: `tests/unit/test_ebo_wire.py` (synthetic responses that follow the verified names; not recordings of EBO).

## 10. Offline pipeline (`pipeline.py`)

`process_values`, `process_history`, `process_alarms` take an already-received response (plain dict) and return `PipelineResult(batches,
evidence, records, dropped)`. Chain: `wire.parse_*` -> internal readings -> `normalize_*` -> `build_batches` -> `RetrievalEvidence`. No I/O.
- Every entry requires an APPROVED mapping (digest-bound, approver Ahmed Zaki) AND the mapping's own `origin` and `source_code`
  (`require_origin`): lab and live never cross. A draft, a changed mapping or a wrong origin raises before anything is parsed.
- Unknown stays unknown: a missing/naive timestamp, an unlisted State token, an unlisted alarm transition/priority and non-numeric
  `Value` text are dropped and counted; no defaults. `retrieved_at` is metadata only.
- Alarm event time: `AlarmTimePolicy(occurred_at_from, decided_by=Ahmed Zaki)` is a required argument with no default (decision still open).
  The WSDL has no time window, so the window is applied client-side (`outside_window` is counted).
- GetAlarmEvents is never built with an empty filter: `OpsRequest.alarm_filter` (`AlarmFilter`: priority range / types, chosen by Ahmed
  Zaki) must be non-empty; `build_requests` omits the operation unless one is given. A non-empty filter still does not bound the time
  range server-side.
- History: the response item must be the requested one (or, with a binding, exactly the recovered ValueItemId, section 14); a response `Unit`
  different from the mapping's `source_unit` drops the rows (`source_unit_mismatch`). Paging facts are recorded, never followed;
  `all_pages_retrieved` is true only when `MoreDataAvailable` is false AND no `MoreDataRef` is present (unknown or contradictory is not "all").
- Values: requested ids that come back neither as a value nor as an ErrorResult are counted (`not_returned`).
Tests: `tests/unit/test_ebo_pipeline.py`; `tests/integration/test_ebo_core_compat.py::test_8_*` (real ingest box, synthetic data).

## 11. Offline runner (T4.1: `runner.py`, CLI `ops-process`)

Processes a SAVED GetValues or GetHistory response file; imports no HTTP/SOAP/socket/Core code (a test asserts that no `requests`, `zeep`,
`urllib3`, database driver or `app` module is loaded and that sockets and DNS are never used). Flow: file checks (regular file, not a symlink,
at most 2 MiB, JSON object) -> `load_mapping` -> `pipeline.process_values` / `process_history` -> optional local output.
- **Input:** a bare response object, or an `ops-probe` result file (the single `ok` row of that operation). Raw SOAP XML is NOT read yet.
- **Guards (unchanged, from the pipeline):** approved mapping with exact content digest and approver Ahmed Zaki; the declared `--origin` and
  `--source-code` must equal the mapping's own; `--origin` has no default; `--retrieved-at` is required, must carry a zone, and is metadata only.
- **GetAlarmEvents is refused** (no alarm filter or event-time policy exists or is defaulted in this phase). GetHistory needs exactly one `--requested-id`.
- **Dry run is the default** (counts on the terminal, nothing written). `--write --out-dir DIR` writes four 0600 files into a NEW directory under
  `local_out/` (an existing run is never replaced): `batches.json` (ingest 1.0 envelopes, marked NOT SENT), `records.json` (normalised records plus
  drop counts), `evidence.json` (technical retrieval evidence; no attestation or coverage fields), `run.json` (counts, sha256 of both inputs and of
  the other outputs; `verify_outputs` re-checks them). Terminal output is counts only, never ids.
- "Validated" means: built by `batch.py` under an approved mapping and normalised by the existing rules. There is no offline Core validator; Core acceptance
  of the same pipeline output is shown by the integration test `test_8_*`, not by this runner.
- Also fixed: `ops_probe.write_results` would have crashed on the `datetime` objects zeep returns (raw responses are now written as ISO-8601 text,
  so a real probe could not have lost its results after sending). Regression test included.
Tests: `tests/unit/test_ebo_runner.py`.

### 11a. Saved WSDL at run time
`ZeepEwsClient(..., wsdl_file=PATH)` builds the SOAP service from a SAVED WSDL on disk. Its transport refuses to load the WSDL or any import over
http(s), so no `?wsdl` request is ever made; the only network traffic is the SOAP POST itself. `ops-probe --execute` now REQUIRES `--wsdl-file`
(an existing regular file); the printed request maximum is operations x 2 (a retry only after a timeout). Without `wsdl_file` the client still
fetches the WSDL (discovery behaviour unchanged). The saved file should be the one whose shapes were reviewed (sha256 in section 9). Tests:
`tests/unit/test_ebo_saved_wsdl.py`.

## 12. History-item recovery (`history_recover.py`, CLI `recover-history`)
Discovery counted one history (`03/`) item in request ordinal 12 but kept no id. The request ledger of the diagnostics file DOES hold the five
container ids of that first-page GetContainerItems request, so they are taken from it verbatim; planning refuses anything else (other operation,
continuation page, more than five or duplicate ids, a non-`00/` id, or no `03` item recorded). `--execute` (separate approval) makes ONE read-only
GetContainerItems request for exactly those ids (retry only after a timeout, at most 2 requests), with the saved WSDL, through the existing allowlist
(`ZeepEwsClient.get_container_items_raw`); GetHistory is never called and nothing goes to Core. Only `HistoryItem` fields of the verified WSDL
(Id, Name, Type, Unit, ValueItemId) plus the 1-based parent position are written, to a NEW 0600 file under `local_out/` (an existing file is never
replaced; no raw reply is kept). The terminal shows counts only. Dry run is the default and reads only the ledger. Tests: `tests/unit/test_ebo_history_recover.py`.
The 24 INVALID_REFERENCE findings and the diagnostics file are read-only inputs and are not altered.

## 13. History-only probe mode
`ops-probe --history-from-recovery FILE --origin ORIGIN` builds ONE GetHistory request for the single history item id read back from a
`recover-history` result file (`history_recover.load_recovered_history_id`: format, successful recovery of exactly one item, `03/` family, evidence
origin equal to `--origin`). Window: exactly ONE hour ending now-5 min (UTC). It cannot be combined with `--inventory`, `--diag-in`, `--list` or the index
options, and `--execute` additionally needs `--out`, `--origin` and `--wsdl-file`. The client is built with `extra_operations={"GetHistory"}` only, so
GetValues and GetAlarmEvents are refused by the allowlist. At most 2 SOAP requests (a retry only after a timeout); no paging follow-up; the raw reply is
written to a local 0600 file; nothing goes to Core. Unchanged on purpose: `pipeline.process_history` and its ValueItemId equality check. Raw SOAP XML
capture was NOT added (undecided). Tests: `tests/unit/test_ebo_history_only.py`.

## 14. History id -> ValueItemId binding (`history_recover.load_binding`, `ops-process --history-recovery --recovery-sha256`)
EBO answered a GetHistory request for a history item (`03/`, H) with records whose `ValueItemId` is another item (`11/`, V). Without a rule the
pipeline refuses this (reply item != requested item). The binding accepts exactly ONE recovered pair and nothing else.

**Rule.** All must hold, otherwise nothing is produced:
1. The recovery file (`ebo-ews-history-item-recovery/1`) is a regular, non-symlink file <= 64 KiB whose SHA-256 equals the value the operator pinned
   (`--recovery-sha256`, 64 lowercase hex). The bytes are hashed before they are parsed, so any edit is refused.
2. Recovery outcome `ok`, exactly one history item; H starts with `03/`, V with `11/`; both exact (no whitespace or control characters, <= 1024 chars).
3. The file's `evidence_origin`, the probe result file's `evidence_origin`, the mapping's origin and `--origin` are identical (lab and live never cross);
   `--source-code` equals the mapping's `source_code`.
4. The saved GetHistory input is an `ops-probe` result file (a bare response cannot prove the request) whose row requested exactly `[H]`, and
   `--requested-id` is H.
5. The reply's `ValueItemId` equals V exactly. V (never H) is the id looked up in the mapping, for the unit check and for every row.
No prefix, wildcard or same-container matching exists; another H, another V or a second pair needs its own recovery file and pin.
Without `--history-recovery` the old rule applies unchanged (reply item must equal the requested item).

**Source identity limitation (format /1).** The /1 recovery file and the probe file record no `source_code`. The source identity of a binding is
therefore the operator's declaration (`--source-code`, matched against the approved mapping), NOT something the saved files prove. This is stated in
`evidence.json` (`history_binding.source_identity_basis = "operator_declared_unverified"` plus a note). The hash pin proves the file is unchanged
since it was pinned; it does not prove who or what it came from. Both are consistent with, not independent proof of, EBO's own statement: the pair
comes from the same EBO server in two responses (GetContainerItems and GetHistory).

**Records.** `source_metadata.point_id` is V (the actual point); H appears only as retrieval evidence (`retrieval_history_item_id`,
`retrieval_binding_sha256`). `evidence.json` carries the pin hash but never an id.

**Evidence changes (GetHistory).** `window` is the REQUESTED window (from the probe row; None when none is supplied, never invented);
`response_range` is the reply's own TimeFrom/TimeTo. `pagination_contradiction` is true when `MoreDataAvailable=false` while a `MoreDataRef` is present;
`all_pages_retrieved` is then false. The reference is recorded and never followed. `reply_unit_reported` is false when the reply's Unit is absent or
`none`: no unit is inferred from it and it is not compared (the mapping's `source_unit` stands as the owner's declaration).
`GetAlarmEvents` still uses the older paging rule (disabled in this phase; not touched).

**Not decided here (owner):** the mapping, State vocabulary (State 0 is dropped as `quality_unmapped` unless the mapping lists it), timestamp sample/log
meaning, the unit for `none`, following `MoreDataRef`, de-duplication (Core idempotency for identical `(asset, metric, observed_at)` is NOT verified).
Tests: `tests/unit/test_ebo_history_binding.py`.

## 15. Single-point GetValues probe (`ops-probe --single-value-index N`)
`--inventory FILE --single-value-index N` (optionally `--diag-in` to keep away from TIMEOUT containers) builds exactly ONE GetValues request with ONE id (inventory
point index N, a value item `01/` or `11/`). It cannot be combined with `--value-index`, `--history-index`, `--list` or `--history-from-recovery`. Validation:
`OpsRequest.single=True` allows one id and no window; without the flag the five-id rule is unchanged. `--execute` additionally needs `--out`, `--origin` and
`--wsdl-file`, and builds the client with `extra_operations={"GetValues"}` only, so GetHistory and GetAlarmEvents cannot be sent by it. Budget: 1 SOAP request, at most
2 (a retry only after a transport timeout, 5 s pause), 30 s per request, no WSDL fetch. The terminal prints counts only, never an id. Dry run is the default.
Not executed; it needs a separate explicit approval. Tests: `tests/unit/test_ebo_single_value.py`.

## 16. Transport trace in probe result rows
`ZeepEwsClient` mounts a tracing HTTP adapter on its session. Every HTTP exchange (the digest handshake sends two) appends `{n, seconds, outcome, digest_leg}`:
`outcome` is `http_<status>`, `connect_timeout`, `read_timeout`, `timeout_unspecified`, `connection_error` or `error_<ClassName>`; `seconds` runs until the response headers or the
failure; `digest_leg` is whether an Authorization header was sent. No URL, header value, body or id is kept. `run_ops_probe` adds to each row `http_exchanges`, `seconds_outside_http`
(time spent outside HTTP, e.g. building the request) and, for a timeout, `timeout_phase` (`connect`, `read` or `unknown`). Retry budget and stop rules are unchanged. Result files written
before this change (for example the first single-point attempt) carry none of these fields and cannot be re-read to supply them. Tests: `tests/unit/test_ebo_transport_trace.py`.

## 17. `probe` command: saved WSDL, no overwrite, transport trace
`probe` (capped GetContainerItems diagnosis probes, at most 3 ids / 6 requests) now requires `--wsdl-file` for a live run (a symlink or missing file is refused) and builds the client
with it, so no WSDL GET is made. `--probe-out` must be a NEW path: an existing file or symlink is refused instead of replaced. Result rows gain `http_exchanges` (same fields as
section 16) and, for a transport timeout, `timeout_phase`. An EBO-reported id `TIMEOUT` (`error_timeout`, HTTP 200 with an ErrorResult) has no `timeout_phase`: EBO answered, it is EBO that could not reach
the server. Dry run and `--list` need neither the WSDL nor a connection. Tests: `tests/unit/test_ebo_probe_trace.py`.

