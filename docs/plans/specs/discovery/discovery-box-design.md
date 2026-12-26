# Discovery box: design (draft v1, 2026-12-17)

**Changed 2026-12-23:** classification, proposals, the decision route and `kind_source` were removed (see `../connector-labels/spec.md`, stage 6). Those parts below are history.

Status: approved by the owner (Amr) in chat on 2026-12-17 as the plan to build from. Slice 1 is authorised. Later slices need the owner's OK one at a time.

## Intent and why
When Anzma is installed at a client site and integrated with their systems, the product must show the client's real estate on the first dashboard open: all buildings, floors, systems and assets as a tree, their physical and logical links, the KPIs, health and freshness, and the **gaps** (assets with no data, links that are broken, points that are not mapped). No demo data. Showing gaps is part of the product mission.

## Roles (owner decision)
- **Connector box:** translator and middleware only. Speaks every protocol (EBO, BACnet, MQTT, databases, CCTV and others) with the client's systems. Reads, returns raw results in one common shape, applies an approved mapping during collection. It does no classification.
- **Discovery box (new, Core side):** reads the raw result, maps, classifies, builds and stores the logical tree, compares runs, publishes gaps. It never talks to a vendor and never imports connector code.
- **Core consumers** (dashboards, alerts, freshness, chat): read the tree only through the Discovery public API.
- Separate boxes so a connector change never forces a change elsewhere.

## Goals
- One tree per site: site, building, floor, system, asset, point. Two views: physical (where) and logical (what feeds or controls what). The client's source systems (BMS, CCTV and others) are nodes too, with connection health.
- Fully automatic after install. The only manual step is the client IT giving a read-only account.
- Re-run discovery later (system added, removed, moved) and compare with the last run: new, changed, missing. Missing is kept and marked, never deleted.
- Folders and containers with no data are shown as "asset, no data" gaps with a reason.
- Every classification carries a confidence value and stays editable on the dashboard. The system approves its own mapping automatically and writes an audit line ("auto-approved by discovery").

## Non-goals
- No control, write or acknowledge path toward customer systems (read-only is the trust boundary).
- No AI-invented structure or metrics: classification is deterministic rules first.
- Reading query history or data content of a client database is not in scope; schema and index catalogue only, through a read-only account, and only in a later slice.
- Saving manual mapping edits is a later slice.

## Anti-goals (failure even if it "works")
- A dashboard that looks healthy because a failed or partial discovery was hidden.
- Any demo or seed data shown as the client's data.
- Discovery code that depends on one vendor (EBO is only the first example).

## Constraints
- Black-box rules: public `api.py` Protocol with `CONTRACT_VERSION`, `errors.py`, private `impl/`; all SQL in the DB box; wiring in `app/shell`; the import-guard allowlist may only shrink.
- Connector runtime stays a separate process and imports nothing from `app/`.
- Core, connector and dashboard run on the same client site, so Discovery may call the local connector runtime directly (token-protected, read-only).
- Core accepts inventory contract versions exactly; v1.2 needed a matching, documented MINOR change first (done in slice 2a: `docs/INGESTION_CONTRACT.md` section 11.2, Ingestion 1.4.0, DB 3.5.0, migration 028).
- Tests never connect to a live database. Goldens are not re-recorded without the owner's decision.

## Approaches considered
- **A. New Discovery box (chosen):** separate owner, clean contract, connector stays passive. Costs more up front and needs a runtime "discover" call.
- **B. Inside the Ingestion box:** cheapest, but mixes two owners and breaks the owner's separate-box rule.
- **C. Connector classifies and pushes the tree:** least Core work, but makes the connector active and vendor-specific; contradicts the owner's roles.

## Architecture
```
Client systems -- vendor protocols --> CONNECTOR box (translator)
                                         | inventory/1.2 raw tree (read-only, on request)
                                         v
                                     DISCOVERY box -- DB box (own tables)
                                         | public API
                      Dashboards, Alerts, Freshness, Chat
```
Chat reaches the connector only through a typed Core tool (default, owner may change it), so scope, audit and evidence checks still apply.

### Contracts
1. **Connector side:** capability `discovery.raw_tree`; inventory snapshot v1.2 (additive) carrying every node (folder or value-holder) with vendor type, parent and path; runtime call `POST /v1/instances/{id}/discover` (read-only, token). Today the runtime has no such call, and MQTT has no discovery at all.
2. **Discovery box API (Protocol, `CONTRACT_VERSION` 1.1.0, built in slice 1):** `run_discovery_from_nodes`, `run_discovery_from_inventory`, `latest_tree`, `diff_runs`, `gaps`, `health`. Decisions recorded 2026-12-17:
   - **Gap reasons:** `no_data`, `discovery_incomplete`, `orphan_parent_missing`, `unmapped_points` and `parent_cycle` (a cycle is cut once, at the smallest external_id, and that node is flagged). A node stores EVERY reason that applies (no priority); `gaps()` returns one entry per node and reason. An incomplete listing never claims `no_data`.
   - **Missing:** a node that disappears from a complete listing is kept and marked `missing`; an incomplete listing marks nothing missing, and a node it does not list keeps its earlier status (2026-12-27). `run.missing_count` = all nodes currently marked missing; `diff.missing` = nodes that went missing in that run.
   - **Returned:** a node marked missing in the earlier run and listed again is `diff.returned` (and `run.returned_count`), not `new`.
   - **Inventory adapter:** empty-string optional fields count as not given (None; empty asset type = "unknown"); an empty external_id is refused; more than 50,000 nodes is refused. Private `ConnectorGateway` interface; first implementation is HTTP to the local runtime.
3. **Stored data (DB box):** discovery runs; raw nodes; classified tree nodes (kind, parent, confidence, status, gap reason); logical links; mapping proposals; audit log.
4. **Classification:** rules over hierarchy, names and vendor types; each result has a confidence; low confidence is shown as "needs review", never dropped.

## Slices (each ends with tests and the owner's OK)
1. Discovery box contract, tree-building from existing snapshot fixtures, run-to-run diff, gap detection, auto-approval audit. No connector or Core route change.
2. Inventory v1.2 contract, runtime `discover` call, EBO and BACnet raw-tree output. **2a (done, on fixtures): the v1.2 contract, SDK, EBO and BACnet raw-tree output, Core acceptance and storage, adapter read; `no_data` now arises from real stored data. 2b (open): the runtime `discover` call and the connector gateway.**
3. Classification engine, matching to our buildings, metric suggestions.
4. Dashboards and alerts read the tree; gap display; unmapped counts.
5. MQTT discovery and the database-schema driver.

## Risks and open items
- Classification accuracy depends on client naming (mitigated by confidence and editing).
- Nothing is verified against a real client system; slices 1 to 4 run on fixtures.
- Owner's meeting changed the phase plan (EBO moved); the new plan has not been shared yet. Docs that say "EBO is Phase 1" are to be updated once it is.
- Matching rules and the Core `1.0` version blocker also need Ahmed's review where they touch his files.

## Owner decisions (Amr, 2026-12-20)
Source: owner's answers in chat to the work-order questions (draft work order 2026-12-20). Items marked PENDING are not decided.

| # | Decision | Status |
|---|---|---|
| 1 | Workflow: discovery runs automatically when the client sets the app up, and again whenever the client changes a system or something in the dashboard. Discovery tells the connector to read all systems and the database information; the connector returns the result to Discovery; Discovery hands the result to Core; Core analyses it and the dashboard shows it. All steps automatic. | decided |
| 2 | Core uses a separate discovery-only token toward the runtime (never the operator control token). | decided |
| 3 | Core reaches the runtime over TLS on the internal network. | decided |
| 4 | The first discovery starts automatically when an instance is running and no discovery exists; if the runtime is not up yet, retry automatically with backoff. | decided |
| 5 | No `discovery_attempts` table (migration 029). Failures are solved (automatic retry), not recorded. Residual risk to keep visible: a failed discovery must still not look healthy (anti-goal); show the failure in the source-health node from the runtime status. | decided, risk noted |
| 6 | The source-to-runtime-instance link lives in Core config. | decided |
| 7 | Mapping approval: option A (owner approved 2026-12-20). Auto-approve high-confidence, non-safety mappings with an audit line; the rest are shown as needs review and stay out of KPIs until confirmed; safety-relevant points (fire, life-safety, emergency power, access doors) always need review. A minimal approve/reject step (no free-form editing) is added inside slice 3. Customer-facing wording: automatic discovery, guided review. | decided |
| 8 | How the raw tree travels: the connector returns it to Discovery; Discovery stores it through a new additive Ingestion public method for a trusted internal caller (one validator, one write path). Owner said yes on 2026-12-20; the contract is written in step 2b.1 (section below, `docs/INGESTION_CONTRACT.md` section 11.2). | decided |

| 9 | Node kinds: building, floor, zone (room), equipment (HVAC, electrical, metering, ...), point, source (the client's source system), folder, unknown. Every node starts unclassified (confidence 0.0, slice 1); slice 3 classifies it with a confidence 0..1 and a reason. | decided (built slice 3) |
| 10 | Auto-approve at confidence >= 0.85 with the audit line "auto-approved by discovery" (counts only); below 0.85 the proposal is "needs review" and stays out of KPIs and dashboards until approved. Safety-relevant points (fire, life safety, emergency power, access doors) always need review. | decided (built slice 3) |
| 11 | One source = one building (`data_sources.building_id` is NOT NULL, Ahmed's table). A source whose tree has several building nodes shows "needs review: multi-building source". Discovery only PROPOSES (building, equipment-to-asset match, metric suggestions) and never creates or changes Core rows. (Changed 2026-12-23: with `ANZMA_DISCOVERY_CREATE_ASSETS` on, discovery asks Ingestion to create assets; see `charts/design.md`.) | decided (built slice 3) |
| 12 | A minimal approve/reject step records the decision, the user id and a durable audit row; no free-form editing. | decided (built slice 3; route and permission in slice 4) |
| 13 | Retention: keep the last 20 classification runs per source; never delete missing nodes. Customer wording: "automatic discovery, guided review". | decided (built slice 3) |

Not decided yet: scope rules for the tree routes, chat tool, MQTT listen window, which databases first. EBO phase position waits for the new plan from the owner's meeting.


## Runtime discover call and the connector gateway (slice 2b)

Step 2b.1 (2026-12-20): contracts only, nothing is built. This is the SMALL design the owner chose on 2026-12-20 (one blocking call, shared network namespace). Labels: **[verified]** read in code or a doc, **[decision]** owner decision, **[proposal]** my choice with the reason, **[open]** needs the owner. Runtime side: `docs/RUNTIME_DEPLOYMENT.md` section 8. Ingestion side: `docs/INGESTION_CONTRACT.md` section 11.2. Capability: `connectors/sdk/README.md`.

### 1. Flow [decision 1]
A trigger calls `discover_now(source_code)`. Discovery maps the source to a runtime instance and calls `POST /v1/instances/{id}/discover` once. The runtime walks the source read-only and returns the `inventory/1.2` snapshot in the reply. Discovery checks it (section 5), stores it through the trusted Ingestion store, runs `run_discovery_from_inventory`, and the dashboard shows the result. Automatic; a failure is retried and shown.

### 2. Ports and the box rule
[verified] Discovery may import only Config and DB (`docs/BLACK_BOX_ARCHITECTURE.md`, Discovery paragraph). It does not import the Ingestion box. [proposal] Two narrow ports are defined in Discovery's `api.py` and wired by the Container: `ConnectorGateway` (below, implemented by private `HttpConnectorGateway`) and `InventoryStore.store(source_code, body)` (implemented over the Ingestion trusted store; maps its error to a private error carrying only the fixed `code`). `discovery_box(db, *, gateway=None, store=None, settings=None)`: slice-1 callers are unchanged; `discover_now` without them raises `503 RUNTIME_NOT_CONFIGURED`. No box-matrix change.

### 3. `ConnectorGateway` (private, `impl/gateway.py`) [proposal]
One method: `discover(instance_id: str) -> dict` (the snapshot). Typed errors carry a fixed `code` (never runtime or vendor text); Core handling follows the runtime table (`docs/RUNTIME_DEPLOYMENT.md` section 8.3):

| Error | From | Class |
|---|---|---|
| `NotConfigured` | no URL, token file or map entry | stop |
| `Disabled` | `503 DISCOVERY_DISABLED` | stop |
| `InstanceNotFound` | `404` | stop |
| `Unsupported` | `422 CAPABILITY_MISSING` | stop; state shows unsupported, never an empty tree |
| `TooLarge` | `413 DISCOVERY_TOO_LARGE`, or reply over Core's cap | stop |
| `SourceAuthFailed` | `502 SOURCE_AUTH_FAILED` | stop (retrying could lock the customer account) |
| `Rejected` | snapshot failed section 5 or Ingestion `422` | stop (`SNAPSHOT_REJECTED`) |
| `AuthFailed` | `401` | stop (changed 2026-12-20, security M2: on the shared loopback the limiter counts one address, so a wrong token locks the operator out for 60 s); WARN log with the fixed code; `run_due` ends its pass at the first one; the owner fixes the token and calls `discover_now` |
| `RateLimited(retry_after)` | `429` (limiter or `DISCOVERY_TOO_SOON`) | retry, wait the larger of 5 min and `Retry-After` (cap 15 min) |
| `Unreachable` | connect error, timeout, `409` (`INSTANCE_NOT_READY`, `INSTANCE_BUSY`, `DISCOVERY_RUNNING`), `502 SOURCE_UNREACHABLE`, other `5xx` | retry |
| `Timeout`, `SourceError` | `504 DISCOVERY_TIMEOUT`, `502 SOURCE_ERROR` | retry; stop after 3 in a row (O7) |
| `BadResponse` | not JSON, wrong type, missing or oversize length, redirect, unexpected shape | retry; repeated: WARN log |

### 4. `HttpConnectorGateway` rules [proposal unless marked]
* Sync `httpx.Client(follow_redirects=False, trust_env=False)`, the options of the existing runner client; note that client is `httpx.AsyncClient` [verified `app/api/connector_setup_api.py:101`]. A redirect is `BadResponse`.
* **Fixed URL from config only:** `ANZMA_DISCOVERY_RUNTIME_URL` must be `http://` plus a loopback host (shared namespace); anything else is `InvalidSetting`. The gateway builds only `<base>/v1/instances/<id>/discover`; `instance_id` must match `^[a-z0-9][a-z0-9_.-]{0,63}$`. No URL, host or path ever comes from a request, a database row, the runtime's reply or the source system (SSRF stance: one fixed target chosen by the installer). TLS and certificates are not part of this link (shared namespace); a remote runtime would need that design later.
* **Bounded reply:** connect timeout 5 s, total deadline `ANZMA_DISCOVERY_TIMEOUT_SECONDS`; the cap is the 32 MiB constant; requires `Content-Type: application/json`; a missing or too-large `Content-Length` is refused BEFORE reading; read in chunks with a running counter, abort at the cap (streaming, never an unbounded `response.json()`); `json.loads` rejecting `NaN`; top level an object with `snapshot` an object.
* **Token never logged:** read from its file at each call, held in one local variable, sent as `Authorization: Bearer`, never stored on the object, in `repr`, exceptions, logs or settings. A failed file read is `NotConfigured` naming the variable, not the path. Log lines carry route label and status only.
* **Read-only by shape:** one method, one `POST` that starts a read.

### 5. Trusted-path checks and what is untrusted [proposal]
Before storing, Discovery enforces: `scope == local_server`; `evidence_origin == live_customer_site`; `connector_id` equals the one expected for that instance; `generated_at` not later than now plus 5 minutes. A failure is `SNAPSHOT_REJECTED`, nothing stored. [open O3: a simulator-backed stack also says `live_customer_site`; the strict rule stays until the owner says how to tell it apart.] The tree is SENSITIVE and every name, path and type in it is untrusted vendor text: it is never logged, never put into a prompt, and shown only escaped. The deny list of personnel and security object types and the BACnet `address` removal are done in the adapter (SDK README). **Changed 2026-12-22 (owner):** with `ANZMA_DISCOVERY_ACCEPT_TEST_DATA=1` (test installs only, off by default) `lab_restored_backup` is also accepted and stays marked so: the discovery run records `test_data` (migration 032), every reader labels it, it is never compared with live data, and with the switch off test runs are not served.

### 6. Config box settings and the source map [proposal]
New reader `discovery(environ=None) -> DiscoverySettings` and `Settings.discovery` (Config **2.2.0 -> 2.3.0**, MINOR) [verified pattern: `ConnectorSettings`, `app/boxes/config/impl/settings.py:396-466`]. Invalid values raise `InvalidSetting` (fixed message naming the variable; no value, path or secret), unlike `ANZMA_RUNNER_URL` which is silently ignored with a warning [verified `_runner_url`]: a half-configured discovery must not look disabled. The token file is read by the gateway, not held in `Settings`; `repr` shows no path.

| Variable | Default | Validation |
|---|---|---|
| `ANZMA_DISCOVERY_RUNTIME_URL` | empty = not configured | `https://` + host, or `http://` only for a loopback host (127.0.0.1, localhost, ::1); optional port, no credentials, path, query or fragment [changed in 2b.7 from loopback-only: https is accepted for a later remote runtime; the gateway verifies TLS] |
| `ANZMA_DISCOVERY_TOKEN_FILE` | empty | required when the URL is set; content ASCII, 32 to 256 characters (checked by the gateway at each call: a bad file is `NOT_CONFIGURED`; Config only holds the path); a single-file mount (never the runtime secrets volume), never an env value |
| `ANZMA_DISCOVERY_SOURCE_MAP` | empty | `source=instance/connector_id` pairs, comma separated, e.g. `site-a-bms=site-a-ref/anzma.bacnet-ip`; source matches `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`; at most 200; no duplicate source or instance |
| `ANZMA_DISCOVERY_TIMEOUT_SECONDS` | 700 | 660 to 3700 (the 60 lower bound is moot), and at least the runtime walk limit + 60 s (the reply transfer is not counted in the walk time; a mismatch makes Core time out every attempt and re-walk the customer's system). Config cannot see the runtime's `ANZMA_DISCOVERY_WALK_SECONDS`, so it checks against the default 600 s (700 >= 660) and the install doc says to raise both together [proposal] |

The reply-size cap is a constant in Core's gateway equal to the runtime's (32 MiB, one value, settled by O2), not a setting.

The source-to-instance link lives in the map [decision 6]: non-secret deployment configuration, next to where the installer already pairs a source with an instance (`docs/RUNTIME_DEPLOYMENT.md` section 4); it also carries the expected `connector_id`. A source with no entry is `not_configured`.

### 7. Public methods added (Discovery **1.2.0 -> 1.3.0**, MINOR; slice 3 built `classify_latest` / `proposals` / `decide` first and took 1.1.0 -> 1.2.0)
* `discover_now(source_code) -> DiscoveryRun`: ONE attempt, synchronous, called from the trigger loop or a future route, never from a request thread that must answer fast. Order: (1) if a fetched snapshot is held for this source (a store failed earlier), skip the walk and store that copy; else call the gateway; (2) check (section 5); (3) store; (4) `run_discovery_from_inventory`; (5) drop the held copy. If storing fails after a successful fetch (Ingestion `503`), the copy (at most 32 MiB per source, memory only) is kept and the next attempt stores it WITHOUT walking again. Raises `DiscoveryError` with new fixed codes `404 SOURCE_NOT_MAPPED`, `503 RUNTIME_NOT_CONFIGURED`, `502 DISCOVERY_FAILED` (the gateway `code` in a fixed field), `409 DISCOVERY_IN_PROGRESS` (one attempt per source at a time in a process).
* `discovery_state(source_code) -> DiscoveryState`: plain data, never raises (section 9).
* `sources_due() -> list[str]`: mapped sources that need an attempt now (section 8).

### 8. Triggers and retry [proposal unless marked]
A loop in the app shell ticks every 60 s (constant, like the existing loops) and runs each due source through `discover_now`, one at a time. A source is due when:
* **no run exists for it, even if the runtime is down** [decision 4]; the attempt then fails and retries; or
* its last attempt failed with a retry-class error and 5 minutes have passed (or the larger `Retry-After`).
**Retry is one fixed wait of 5 minutes, repeated** until success; stop-class errors (capability missing, instance not found, too large, snapshot rejected, discovery disabled or token missing, source auth failed, runtime auth failed) do not retry and are due again only on a trigger or after the configuration is fixed. No schedule, jitter, budget or give-up timer. **Minimum gap:** the runtime refuses a walk until 10 minutes after the END of the last walk (`DISCOVERY_TOO_SOON`); Core just honours it.
Re-running when the client changes a system or something in the dashboard [decision 1]: which Core event or call counts is **[open O4]** and touches the dashboards area, so it is not designed here. **T2 (built, O4 interim):** a source is also due when the runtime process started after the source's newest run. Core reads the start time from the runtime's unauthenticated `/livez` (`started_at`, the process start only; the discovery token still has no status view and sends none); an unreachable runtime or one without the field is not a reason, never a failed source. After the new run is stored the source is not due again. The explicit trigger would be one call into `discover_now` (or a future `request_discovery`), coalesced by the 10-minute runtime gap.

### 9. State, visibility, failure
`discovery_state(source_code)` returns `status`, `last_run_id`, `last_good_run_at`, `last_attempt_at`, `next_attempt_at`, `last_error_code` (a fixed token). `status` is one of:
* `never_run`: no run exists and no attempt has succeeded;
* `retrying`: the last attempt failed with a retry-class error; `next_attempt_at` is set; `last_error_code` shown;
* `failed`: a stop-class error; no automatic retry; `last_error_code` shown (including unsupported);
* `unverified`: a run exists but this process has no success for it (after a Core restart), or the newest run has incomplete nodes (code `INCOMPLETE`; no automatic re-walk, the next trigger does it);
* `ok`: the newest attempt in THIS process succeeded AND the run has no `discovery_incomplete` node. Only then.
A source with no run is never `ok`. While retrying or failed, `latest_tree` keeps serving the previous tree and `last_good_run_at` says how old it is. The source-health node (slice 4, step 4.4) shows this state; slice 2b provides the method only. No `discovery_attempts` table [decision 5]; the residual risk (a Core restart forgets a failure) is covered by `unverified`.

### 10. Versions
Discovery 1.2.0 -> 1.3.0 (1.1.0 -> 1.2.0 was slice 3); Ingestion 1.4.0 -> 1.5.0; Config 2.2.0 -> 2.3.0; DB unchanged (no SQL, no migration).

**Step 2b.8 status (2026-12-20):** Ingestion 1.5.0 is built (`trusted_inventory_store`, fakes only). The port in Discovery's `api.py` is `InventoryStore`, passed as `discovery_box(db, inventory_store=)`; the four checks of section 5 are `store_checked` in `app/boxes/discovery/impl/trusted.py` (in Discovery, as section 5 says). `discover_now` and the Discovery 1.2.0 bump are still step 2b.10.

**Steps 2b.7 and 2b.9 status (2026-12-20):** Config 2.3.0 (`discovery()`, `DiscoverySettings`) and `HttpConnectorGateway` are built, fakes only (`httpx.MockTransport`; no stack was run). Public in `discovery/api.py`: `ConnectorGateway`, `http_connector_gateway(settings)` (None without a runtime URL), `GatewayError` (fixed `code`, `retry`, `retry_after`; codes in `errors.GATEWAY_CODES`: the section 3 table plus `TLS_FAILED`, retry; `504 DISCOVERY_TIMEOUT` is `TIMEOUT` and `502 SOURCE_ERROR` is `SOURCE_ERROR` (both retry, stop after 3 in a row, O7), busy and not-ready are `UNREACHABLE`, too-soon is `RATE_LIMITED`, as the table says). The Container passes the gateway into `discovery_box(gateway=)` only when `ANZMA_DISCOVERY_RUNTIME_URL` is set; Discovery's health reports a failing source since 2b.10 (below). Retry wait and minimum gap are not settings.

**Steps 2b.10 and 2b.11 status (2026-12-20): built with fakes only, awaiting audit. Discovery 1.3.0** (1.2.0 was taken by slice 3; MINOR, additive). `discover_now`, `discovery_state`, `sources_due`, `run_due` in `impl/attempts.py` (state in memory, no table); `discovery_box(source_map=)`, wired by the Container from `settings.discovery.source_map`. Deviations from sections 7 to 9: no `DiscoveryState.last_*` beyond the fields below; the O7/O8 owner decisions are built (TIMEOUT / SOURCE_ERROR stop after 3 in a row; an incomplete tree is retried once after 1 hour); the restart trigger (T2, O4 interim) is now built: `sources_due` also selects a source whose runtime started after its newest run (private gateway method `runtime_started_at()` reading `/livez`; no contract change, still 1.4.0). The tick is `LiveAlerts._discovery_loop` in `app/shell/app.py` (every 60 s, `asyncio.to_thread`, started only when the runtime URL and a source map are set). Health: `discovery.health()` is `degraded` with a `sources` check (counts only) while a source is retrying or failed; never_run / unverified do not degrade it (owner may decide otherwise). `GatewayError` gained `TIMEOUT` and `SOURCE_ERROR`; `DiscoveryError.reason` carries the fixed gateway code of `502 DISCOVERY_FAILED`.

### 11. Trade-offs of the small design
A long blocking request (up to the walk limit) holds one runtime thread and one Core worker thread; the runtime must be on the same site and namespace as Core (a remote or multi-site runtime needs the TLS design later); after a lost reply the walk repeats (after the 10-minute gap) instead of resuming; the runtime shows no discovery state of its own, so Core's state is the only view; every process in the Core container can reach the operator surface on loopback and the limiter sees one address (`docs/RUNTIME_DEPLOYMENT.md` section 8.6).

### 12. Open questions for the owner
* **O1** Should the operator token also be accepted on the discover route? Recommended yes (the operator can already start and stop; the route is read-only).
* **O2** Is 32 MiB the right cap on the reply (one constant, the same in the runtime and in Core)? Core's HTTP route caps a push at 5 MiB, so a 5 to 32 MiB snapshot works through Discovery only. Smaller is possible; gzip is a later lever, not designed.
* **O3** How is a simulator-backed stack told apart for `evidence_origin`? Today the strict rule says `live_customer_site` for every runtime walk, so a simulator stack also claims "live".
* **O4** Which dashboard actions count as "client changed a system or something in the dashboard"? There are three dashboard write calls today: `PUT /layout`, `POST /layout/restore-default` and `PUT /layout/default/{role_id}` ([verified] `app/api/dashboard_builder_api.py:280,294,304`). None of them changes a system or a source (they change layouts), so a system-change trigger needs a decision; a hook touches the dashboards area.
* **O5** Run a refresh walk at each Core start to clear `unverified`? Recommended no (one extra walk of the customer's system per Core start); keep `unverified`.
* **O6** Confirm that the two-role token (operator, discovery) is not the named-tokens item A5 and does not authorise it.
* **O7** `504 DISCOVERY_TIMEOUT` and `502 SOURCE_ERROR` are retry errors with no limit, so a site whose walk always hits the limit gets a 600 s walk about every 15 minutes forever (5 minute wait, then the 10 minute gap). Should a timeout become a stop error after N attempts? Recommended yes, N=3, then `failed` and wait for an owner action.
* **O8** An incomplete tree (`unverified`, code `INCOMPLETE`) is never re-walked: `sources_due` never selects a source that has a run, and no trigger exists until O4 is answered. Should an incomplete result be retried once after a longer wait?
* **O9** The BACnet `address` removal from node metadata and the personnel/security deny list change an existing adapter's output. Confirm? Recommended yes (drop addresses).
Answered: the token for Core is a file, not an env value (owner: file).

### 13. Tests the next steps must write (numbered)
Runtime and SDK (2b.2 to 2b.6):
1. SDK: `discovery.raw_tree` in the vocabulary; conformance flags declared-without-method, method-without-declaration, and an undeclared probe that returns an empty page; BACnet passes; MQTT and Reference REST refuse `UNSUPPORTED_CAPABILITY`.
2. EBO: `discover_nodes` pages concatenated equal `raw_nodes()`; a cursor resumed in a new process gives `parent_unlisted` and `complete=False`. BACnet nodes carry no `address`; deny-list types never appear.
3. Walk: a multi-page walk (cursor followed to the end) of a fake adapter gives a snapshot Core's `validate_snapshot` accepts, with the fixed fields; a failed page or point list gives an incomplete snapshot (`listing_failed`, a count); three in a row or an auth failure fail the walk; over 50,000 nodes, 200,000 points or 32 MiB is `413 DISCOVERY_TOO_LARGE` with no snapshot (a synthetic 50,000-node tree records the size and memory in the doc); the walk limit gives `504`; calls are at least 100 ms apart (fake clock); no file is written.
4. Route: `200` with the snapshot; a second concurrent request is `409 DISCOVERY_RUNNING` with no detail; a request within 10 minutes of the walk end is `429 DISCOVERY_TOO_SOON` with `Retry-After`; unsupported adapter `422 CAPABILITY_MISSING` versus a supported empty tree `200` with 0 nodes; instance not running `409`; scheduled run in flight `409 INSTANCE_BUSY`; unknown instance `404`; missing `Content-Length` accepted as empty, invalid `411`, `{}` accepted, other body `422`, over 1024 bytes `413`; the discover route is matched before the `_INSTANCE_PATH` action check and `discover` is not in `ACTIONS` (start/stop/reset/test-connection answers unchanged); an unauthenticated `POST` with an invalid `Content-Length` (today `411` then `401`) and with an oversized body (today `413` then `401`) each get exactly one response (`401`): authentication comes first, the existing double-response bug must not repeat.
5. Tokens: the discovery token works on discover only (`/livez` stays unauthenticated and needs no token) and gets `403 TOKEN_SCOPE_DENIED` on start, stop, reset, test-connection and both GET status routes (the `403` does not count toward the limiter); the operator token keeps every old route and answer (and the discover route if O1 is yes); equal tokens refuse to start; a missing token file gives `503 DISCOVERY_DISABLED` while operator routes work; both secrets are compared on every request; five wrong tokens give `429` even for the right one; authentication comes before `404` on every path.
6. No leak: audit lines and logs for every route and failure contain no token, node id, vendor text or path (canary strings in the fake adapter); the audit line has exactly the section 8.5 fields.
Core (2b.7 to 2b.11):
7. Config: defaults; each invalid value (non-loopback or https URL, userinfo or path, short token content, duplicate source or instance, out-of-range number, timeout below 660 s) raises `InvalidSetting` naming only the variable, with no value, path or secret; `repr` shows no path; version 2.3.0 and the fake updated.
8. Ingestion: the trusted store stores a valid 1.2 body, replays the same id and hash, returns `409` for another hash, `422 SOURCE_MISMATCH` for a wrong `source_code`, `404` for an unknown source, `422 HASH_MISMATCH` for a bad hash; it is not on the `IngestAPI` Protocol; no module under `app/api/` imports it (test); no route, route-list or OpenAPI change.
9. Gateway (stub HTTP server on loopback): happy path; reply over the cap refused before and during reading; missing length refused; a redirect refused and not followed; each runtime status and code maps to the table in section 3; the token never appears in any log record, exception or `repr` (canary); requests go only to the configured base and the one route shape.
10. Section 5 checks: wrong scope, origin, `connector_id` or a `generated_at` more than 5 minutes ahead is `SNAPSHOT_REJECTED` and nothing is stored.
11. `discover_now` (fake gateway and store, injected clock): success gives a run with `node_count` > 0; runtime down gives `retrying` with `next_attempt_at` 5 minutes later and a later success; a stop-class error does not retry; `Retry-After` larger than 5 minutes wins; a store failure after a successful fetch retries the STORE only (the gateway is called once); repeated `AuthFailed` or `BadResponse` logs a WARN with the fixed code and no text; two concurrent calls give `409 DISCOVERY_IN_PROGRESS`; an incomplete snapshot gives `unverified` and no automatic re-walk; a gateway failure never writes a run.
12. `discovery_state` and `sources_due`: no run is never `ok` and is due even when the runtime is down; `ok` only after a success in this process with no incomplete node; `unverified` after a restart (fresh box over a DB with a run); the old tree is still served while retrying; failed and stop-class sources are not due; no demo data is written.
13. `tests/unit/test_box_boundaries.py` green with no new allowlist entry; Discovery imports neither `connectors` nor the Ingestion box; `connectors/runtime` imports nothing from `app/`.
14. Runner (2b.12, owner says when): runtime and Core in one shared namespace with the BACnet simulator and generated tokens: a stored run with `node_count` > 0 and a `no_data` gap; no secret in any log.

### Owner decisions on the slice 2b open questions (Amr, 2026-12-20)
The owner accepted all nine recommendations. O4 is a workaround, not a final answer.

| Q | Decision |
|---|---|
| O1 | The operator token is also accepted on the discover route. |
| O2 | Reply cap stays 32 MiB; gzip only later if needed. |
| O3 | A simulator is told apart by an explicit flag on the instance; only a non-simulator instance may state `live_customer_site`. |
| O4 | Interim trigger for 'client changed a system' = runtime restart. A dashboard hook waits for a real add/remove-system action (still to be decided). |
| O5 | No refresh walk at each Core start; state stays `unverified`. |
| O6 | The two-role token is not the named-tokens item A5. |
| O7 | A walk that keeps timing out becomes a stop error after 3 attempts, then waits for an owner action. |
| O8 | An incomplete tree is retried once after a longer wait. |
| O9 | BACnet device addresses are dropped from node metadata; a deny list of personnel and security object types is added in `discover_nodes` (changes an existing adapter's output). |

## Classification, matching and review (slice 3, built 2026-12-20, fakes only)

Built: `impl/classify.py` (rules), `impl/matching.py`, `impl/review.py`; migration `029_discovery_classification.sql` (`discovery_class_runs`, `discovery_proposals`); DB box `impl/discovery_class_rows.py`; Discovery 1.2.0 `classify_latest(source_code)`, `proposals(source_code, state=None)`, `decide(proposal_id, approve, decided_by)`. Labels: **[verified]** by a unit/contract test with fakes; **[not verified]** never run on a database.

- **Rules [verified]:** 13 rules, first match wins, names and types lower-cased and split on punctuation. Vendor type: building, floor, zone, equipment (AHU, FCU, VAV, CRAC/CRAH, PDU, UPS, chiller, boiler, pump, meter, panel, generator, fan, compressor, cooling tower, transformer, switchgear), point (point, sensor, analog, binary, multi-state, input, output), folder, and source (root node only) at 0.90-0.95. Node name: zone words 0.80 (always needs review), equipment words 0.90, building words 0.90, floor words 0.90, a bare token L1 / F12 only 0.60 (review: it can be an electrical phase or a fan; the vendor type `floor` still gives 0.95), point words on a leaf 0.80 (always needs review). No match: has children = folder 0.60, else unknown 0.0 (needs review). Each reason names the rule id and the matched word.
- **Safety [verified]:** the text (type, name and path; whole tokens outdoor/indoor removed; all spaces and punctuation removed) is searched for the SUBSTRINGS fire, smoke, sprinkler, emerg, lifesafety, door, access, egress, evac, facp, fsd, and the WHOLE WORDS epo and ats, so `FireAlarmPanel` and `EMERGENCYPOWER` are caught; flagging too much is the safe direction. A node is also safety when any ancestor is (the parent chain is walked, cycle-safe), even when the vendor path is empty. Since Discovery 1.7.0 a strong safety item is `auto_approved` (owner decision 2026-12-21; migration 030 drops the 029 CHECK that forbade it); a weak or fuzzy-matched one still needs review. Names in Arabic or other languages are OUT OF SCOPE of these rules. The abbreviation list must be confirmed against a real site. Rule order and the generated rule table: `classification-rules.md` (a container typed `folder` takes its name's kind; `folder.type` is the last rule).
- **Building:** the proposed building is the source's own `data_sources.building_id` (`ClassificationRun.building_id`); more than one building node sets `multi_building` and sends those nodes to review. Nothing is matched to Core buildings by name.
- **Equipment to asset [verified]:** read-only query of the assets of that building; exact normalised name or asset code = 1.0, else similarity >= 0.8, at most 3 candidates stored on the proposal; a fuzzy candidate counts only when its numbers equal the node's (`Chiller 3` never gets `Chiller 1`); a best candidate below 1.0 (not an exact name or code) or two equally good candidates = needs review. No candidate = no proposal. Core rows are never written.
- **Metric suggestions [verified]:** stored as a `TEXT[]` column on the proposal (smaller than a table): words temp/temperature, humidity/rh, kw/power, smoke map to `temperature`, `humidity`, `power_kw`, `smoke_level` (existing `metric_types`). Raw nodes carry no units, so rules read words only; no rule = no suggestion. The mapping engine is not called.
- **Review:** `decide` moves a `needs_review` proposal to approved or rejected, stores `decided_by` and `decided_at`, writes one `discovery_audit` row (actor `user:<id>`; counts hold proposal id, user id, class run id and the node's `external_id`: the vendor's opaque id, no name or path, kept so the row still means something after retention deletes the proposal). A decision that loses a race with another decision gets 409 `PROPOSAL_NOT_REVIEWABLE` (the UPDATE only changes a `needs_review` row). `decided_by` must be 1 to 2^63-1. An auto-approved or already decided proposal gives 409 `PROPOSAL_NOT_REVIEWABLE`; unknown id 404 `PROPOSAL_NOT_FOUND`. A rejected proposal stays listed.
- **Audit:** one `classified` row per classification run (counts only: nodes, auto_approved, needs_review, safety); the message is "auto-approved by discovery" only when something was auto-approved, else "classified by discovery".
- **Decisions carry over [verified]:** a new classification run copies an earlier approve/reject (with `decided_by`, `decided_at`) onto the same node when its kind is unchanged; a changed kind, safety nodes included, goes back to `needs_review`.
- **Retention [verified with the fake]:** after each classification run the newest 20 per source stay; older classification runs and their proposals are deleted. Discovery runs and nodes are never deleted.
- **Not built (parked):** gap states `unsupported` and `source_silent` (the engine has no signal for them: slice 4/5), `needs_review` as a gap reason (counts are on `ClassificationRun` instead, because gap reasons are stored per node and fixed by migration 027), route and permission (slice 4).

### Automatic classification and the two views (steps 3.6 to 3.8, Discovery 1.3.0 -> 1.4.0, MINOR, additive; no migration, DB box unchanged)
- **3.6 Classification after a successful run.** `discover_now` calls `classify_latest(source_code)` once after every SUCCESSFUL discovery (incomplete trees included). A failed or retrying discovery does not classify. A classification error never turns a successful discovery into a failed one: `discovery_state` stays as the discovery left it, the fixed error code is logged (WARNING, code only) and remembered in memory, and `health()` adds a `classification` check (counts only) and reports `degraded` until a later classification succeeds. Nothing is stored for the failure (no `discovery_attempts`-style table, owner decision 5). Calling `run_discovery_from_nodes` / `run_discovery_from_inventory` directly does not classify (only `discover_now` does). A deployment without migration 029 shows `degraded` with the `classification` check, which is correct: classification cannot run there.
- **3.7 Views.** `latest_tree(source_code, view="physical")`; `view` is `physical` (default) or `logical`, anything else is 422 `VIEW_INVALID`. `DiscoveryTree.view` says which one was returned.
  - **physical** = the stored tree exactly as before: building > floor > zone > equipment > point as the vendor's parent links give it (the kind labels come from classification proposals; the tree rows themselves stay `unclassified`).
  - **logical** = the system view: the source system on top, then what it lists. Rules, all deterministic: (1) one derived node `source:<source_code>` (kind `source`, confidence 1.0, name = the source code) is added as the root: every node belongs to exactly one source, so this link is derived, not invented; (2) a node whose parent is stated keeps that parent (a stated link); (3) a physical root hangs under the source node (derived: membership); (4) a node whose stated parent is missing from the listing (`orphan_parent_missing`) or was cut from a cycle (`parent_cycle`) has NO trustworthy link and hangs under a derived `unlinked:<source_code>` group, which exists only when it is not empty and is visible. No node is dropped or duplicated; the only added nodes are the source node and the (optional) unlinked group (an id that clashes with a vendor id gets a `~` prefix until unique).
- **3.8 Links: honest limit.** The raw nodes (`RawNode`) carry ONE relation: the parent. No vendor says "this air handler feeds that zone" today, so there are no stated feeds / serves links, and none are invented (no name-based guessing). Until an adapter exposes them (adapters are parked) the logical view differs from the physical one only by the source node on top and the unlinked group. When stated links arrive they need a `discovery_links` table (run id, from, to, relation, stated-by) and the logical view re-parents equipment under what it serves; that is NOT built because a table with no data source would be a speculative promise. A gap in a missing node is not recomputed: a missing node with no parent hangs under the source node.

### Slice 4 routes (built 2026-12-21, fakes only; `app/api/discovery_api.py`; Discovery 1.5.0: one added method `latest_classification`, MINOR, additive; `decide` re-checks the latest classification)
Customer wording: "automatic discovery, guided review". Discovery only proposes. Since charts stage 3 (`docs/plans/specs/charts/design.md`), discover-now and a placement create or update Core assets when the install sets `ANZMA_DISCOVERY_CREATE_ASSETS=1` (default off). All routes are under `/api/v1/discovery/{source}`; `{source}` = the source code (`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`).

- **Permissions and scope (owner decision).** Reads (`GET tree|gaps|proposals`) need `sources.view`; `POST decision` and `POST discover-now` need `sources.manage` (the existing permission of source setup). Only building-wide scope rows count; a system-restricted role gets 403 `AUTH_FORBIDDEN`. A source outside the caller's buildings, or unknown, is 404 `SOURCE_NOT_FOUND` with the same body (no existence oracle). Writes need a signed-in user id (refused with authentication off). The routes check the permission themselves as well as the middleware. The two policy rows are in `rbac._POLICIES` (GET tree|gaps|proposals -> `sources.view`; POST decision|discover-now -> `sources.manage`) and the route-policy coverage test passes.
- **Changed 2026-12-22 (Discovery 1.10.0): the rule below is now decided by the connector's labels, not by a classification: every node of the newest run labelled and at most one `building` node (`docs/plans/specs/connector-labels/step-b-design.md`); `healthy` no longer needs a classification.**
- **One-building callers (2026-12-21, Discovery 1.8.0, fail closed).** A caller who does not hold every building reaches `tree`, `gaps`, `proposals` and `decision` only while `single_building_run(source)` confirms it: the newest classification was made from the newest discovery run and found at most one building node. Otherwise (never run, unclassified, stale, multi-building) the answer is the same 404 `SOURCE_NOT_FOUND` as an unknown source; reads check again afterwards. `discover-now` is not covered: it returns run counts and state only, and it is how a source gets classified. The chat tool leaves such a source out by the same rule.
- **Text is untrusted.** `external_id`, `parent_external_id`, `name`, `vendor_type` and a proposal `reason` (which quotes a matched word) come from the customer's source system. The UI (the dashboard) must render all five as plain text only, never as markup. Vendor paths, tokens and the raw snapshot are never returned (`path` is deliberately left out of tree and gap items).
- **`GET /{source}/tree?view=physical|logical&limit=200&offset=0`** (limit 1 to 1000). 200: `{source, view, run{run_id, source_code, created_at, complete, node_count, new_count, changed_count, missing_count, gap_count, returned_count}, discovery{...state, no `healthy`: see /gaps}, classification|null{class_run_id, run_id, current}, total, limit, offset, items[{external_id, parent_external_id, kind, confidence, status (active|missing), gap_reasons[], vendor_type, name, point_count, proposal|null}]}`. `proposal` = `{proposal_id, kind, confidence, reason, state, safety, current}` from the newest classification, or null (not classified yet, or a derived `source:`/`unlinked:` node); the tree row's own `kind` stays `unclassified`. `current` is false (and `classification.current` false) when the newest classification was made from another discovery run than the tree shown (`ClassificationRun.run_id` via `latest_classification`): the proposals are then labelled, not silently joined. Errors: 404 `NO_DISCOVERY_RUN`, 422 `VIEW_INVALID`, 503. Items are in the box's order (by `external_id`); the whole tree is read and then sliced (cap 50,000 nodes).
- **`GET /{source}/gaps?limit&offset`** is also the source-health node. 200: `{source, healthy, discovery{status, last_run_id, last_good_run_at, last_attempt_at, next_attempt_at, last_error_code, attempts}, classification (not_run|ok|degraded), run|null, counts|null{no_data, unmapped_points, orphan_parent_missing, parent_cycle, discovery_incomplete, needs_review|null, missing}, total, limit, offset, items[{external_id, name, reason}]}`. `no_data` is shown to customers as "asset, no data". `discovery.status` is `never_run | retrying | failed | unverified | ok`; `healthy` (here only: the tree and discover-now state objects carry none, so the word has one meaning) is true only when the status is `ok`, the run is complete and classification is `ok`. The tree is read once: `run`, `counts` and `items` come from the same run (gaps derived from the tree nodes exactly as the box's `gaps()` does). A source that never ran answers 200 with `healthy: false`, `run: null`, `counts: null` (never a healthy look). `unverified` = a run exists but this Core process has not confirmed it (after a restart). `classification` `degraded` reads the Discovery box-wide `classification` and `schema` checks (a failure for another source also shows: it errs to unhealthy). Freshness = `run.created_at` and `discovery.last_good_run_at`.
- **`GET /{source}/proposals?state=&limit&offset`**: `{source, total, limit, offset, items[{proposal_id, external_id, kind, confidence, reason, state, safety, asset_candidates[{asset_id, score}], metric_suggestions[], decided_by, decided_at}]}`; `state` is one of `auto_approved|needs_review|approved|rejected`. Errors: 404 `NO_CLASSIFICATION`, 422 `STATE_INVALID`.
- **`POST /{source}/proposals/{proposal_id}/decision`** body `{"decision": "approve"|"reject"}` (no other field). The user id of the caller is `decided_by`; the box writes the durable audit row (actor `user:<id>`). 200 = the decided proposal. Errors: 409 `PROPOSAL_NOT_CURRENT` (the id is not in this source's LATEST classification: stale, unknown or another source's, one answer; `decide` itself re-checks under the source lock, so a classification finishing in between gives the same 409), 409 `PROPOSAL_NOT_REVIEWABLE` (auto-approved or already decided), 404 `SOURCE_NOT_FOUND`, 422 (bad body or id). **Staleness is checked in the route** (smaller than adding a source argument and SQL to `decide`): it lists the source's latest proposals and requires the id to be one of them. The route pre-check lists the proposals (up to the node count).
- **`POST /{source}/discover-now`**: one blocking discovery (up to the runtime walk limit; the route is a plain `def`, so it runs in the server thread pool). 200: `{source, run{...}, discovery{...}}`. Errors keep the box code and status: 404 `SOURCE_NOT_MAPPED`, 503 `RUNTIME_NOT_CONFIGURED`, 502 `DISCOVERY_FAILED` (detail also has `reason`, the fixed gateway code), 409 `DISCOVERY_IN_PROGRESS`, 403 `SOURCE_DISABLED`, 422 `SNAPSHOT_REJECTED`. **Pacing:** 429 `DISCOVERY_TOO_SOON` with a `Retry-After` header (seconds) when the last attempt (`discovery.last_attempt_at`) is under 5 minutes old, the box's retry wait, so a button press cannot out-run the automatic pacing; 409 `DISCOVERY_AUTH_FAILED` while the state's `last_error_code` is `AUTH_FAILED` (the owner must fix the token first; a restart or a later success clears it). The pacing memory is the box's in-memory state, so a restart resets it. **Audit:** the middleware's `audit_log` row `api.access_granted` (actor user id, method, path with the source code) is the durable record of who started it, written before the handler runs; a successful run adds Discovery's own audit line. A failed attempt has no `discovery_audit` row (that table needs a run id), and no extra row was added. **Known limit (not fixed now):** a refusal inside the route (system-only role 403, out-of-scope 404, walk already running 409) is recorded by the middleware only as `api.access_granted`, because the middleware has already allowed the request; and the result of a run is not tied to the user, because `discover_now` takes no user id. The decision audit row also stores the proposal's `safety` flag.
- Error body shape is the repo's: `{"detail": {"code", "message"[, "reason"]}}`. Messages are fixed text, never a node name or path.

### Notes for slice 4 (the first two notes are now answered above)
- `decide()` has no source or building scope and no permission. The route must resolve proposal -> source -> building, check the caller's scope (unknown or out of scope = 404, no oracle) and the permission.
- Stale proposals (not from the source's latest classification run) must be refused with 409. Smaller choice: refuse in `decide()` (one comparison with `latest_class_run`), decided when the route is built.
- Matching is O(equipment x assets) inside the source lock. Acceptable now (the cap refuses buildings over 20,000 assets); revisit before `classify_latest` runs automatically on large sites.

### Owner direction on the manager experience (Amr, 2026-12-21; recorded, not yet built)
- **Discovery is background work.** The manager sees the existing dashboard (HVAC, CCTV, Access Control, incidents, alerts, charts), not a Discovery tool. The slice 4 page `app/dashboard/static/discovery.html` is an admin and review page only, not the manager's main experience.
- **Two steps.** Step 1: Discovery supplies the structure and the asset list behind the dashboard (filters, drill-downs). Step 2: Discovery's results decide which systems and charts appear. Everything shown comes from what Discovery found at the client's site; no demo or synthetic data on a client's dashboard. Synthetic data stays our own test material.
- **Asset found, no data yet:** it appears, marked "no data", never hidden (as already decided for gaps).
- **Review (decided 2026-12-21, Amr; replaces the earlier "safety items always need a person" for this stage):** everything is automatic, safety items included. Three safeguards agreed: (1) ONE setting "auto-confirm safety items": on for this stage and the test stack, default OFF in a production install, so turning it back is a setting, not a code change; (2) never silent: the audit row reads "auto-approved by discovery (safety item)" so the safety items no person checked can always be listed; (3) visible on the dashboard: an auto-confirmed safety item carries a small "auto-confirmed, not checked by a person" mark until a person confirms it. No review screen. Known risk: a fire, life-safety, emergency-power or access-door asset can be labelled wrongly and look confirmed. Discovery stays read-only. Not built yet; needs a Discovery classification change, the setting and tests.
- **Open (decision needed before building):** the link from discovered assets to the rows the dashboard reads. Discovery only proposes today and never writes Core rows (slice 3 decision). Writing or deriving the dashboard's assets and locations from approved results is a new design decision.
- **Test target:** a disposable stack with the synthetic data (own `anzma-boxes-` project name, ports 18000-19999); no existing database unless the owner names it.
- **Way to connect Discovery to the dashboard (decided 2026-12-21, Amr: option C).** Step A now: a READ-ONLY "estate" view in the Dashboards box built from the Discovery public API (structure, asset list, "no data" marks, a failed or unverified discovery never healthy, counts from Discovery only); no new tables, no Core rows. Inside step A, first: (1) an empty site reads as "no data", not the 503 "database has no telemetry or events"; (2) a client-install database setup WITHOUT the synthetic seed (schema and seed split; the seed stays as a separate file for our test stack; a DB-box change). Step B later (Core rows from approved results, a "system" field in Discovery, mapping) needs a NEW owner decision on who owns the write path and a notice to Ahmed; not started. Notices for Ahmed before step A touches his files: the static dashboard page, the hard-coded system lists, the chat demo dates (G-35).

### Step A: estate view and empty site (design, 2026-12-21)
**Status 2026-12-22: step A is BUILT, not committed, and not accepted (independent verdict: FAIL, see the work order).** The text below is the original design; where it differs from 'Step A decisions' or the code (the node list needs `equipment.view`; the safety flag and proposal state are returned and the panel shows the mark), the decisions and code win. Labels: **[verified]** read in the code or a document on 2026-12-21; **[assumed]** not checked; **[proposal]** my smallest choice.

**Order inside step A [proposal]:** (1) empty site reads as "no data" (A.3); (2) client-install database without the seed (A.4); (3) the estate view (A.2). Reason: the estate must never be shown next to demo rows, so the database comes first.

#### A.1 Where it lives: the smallest correct choice
The estate view is two new methods of the **Dashboards box** that read the **Discovery public API**. The import matrix (`tests/unit/test_box_boundaries.py` `ALLOWED`, [verified] line 58) lets dashboards import config, db, identity, analytics only.
- **[proposal] Add one matrix edge `dashboards -> discovery`** (one word in `ALLOWED["dashboards"]`, one planned note in `docs/BLACK_BOX_ARCHITECTURE.md` section 4). The dependency is real, so the matrix says so. The violation allowlist (`box_boundaries_allowlist.txt`, 1 entry) is not touched and does not grow. This is an architecture decision: the owner confirms it.
- Alternative 1, no matrix change: the Container passes the Discovery object into `dashboards_box(...)` typed as `Any` or an own Protocol. Rejected: it hides a real dependency from the guard test.
- Alternative 2: compose in a router (no box change). Rejected: the health rule and the counts would live in a route, and the discovery route already holds the `healthy` rule inline.
- **Single `healthy` rule (one owner).** Today the rule lives inside the `/gaps` route body ([verified] `app/api/discovery_api.py`: status ok AND `run.complete` AND classification ok). The estate must not copy it. **[proposal] Move it into the Discovery box as one public method `source_health(source_code)`** returning plain data `{healthy, status, classification, run|None}` (Discovery 1.5.0 -> 1.6.0, MINOR, additive); the `/gaps` route and the estate both call it. Proof that nothing changed: the golden `GET_api_v1_discovery_source_gaps.json` stays byte-equal. Alternative: duplicate the rule (rejected: two rules drift).
- Scope and source list stay in the router (precedent: `discovery_api.py` reads Ingestion for the source -> building scope). New router file `app/api/estate_api.py` (not `frontend_api.py`, Ahmed's file), assigned to the `dashboards` box in `MODULE_BOX`. The scope helpers `_scope` and `_in_scope` must not be copied into a second security copy: **[proposal]** move them unchanged into one small module both routers import (shortcut: [assumed] the boundary test allows a neutral helper module; verify, else copy them and add a test that both behave the same).
- **Dashboards contract: 1.1.0 -> 2.0.0 (MAJOR)** by section 6 of the architecture doc, because A.3 changes a return shape (`window` may be null) and removes a raise (`DashboardsNoData` from `overview`, `trends`, `equipment_health`, `filter_options`). `estate_overview` and `estate_nodes` are the additive part. Alternative that stays MINOR: leave the box methods raising and let `frontend_api.py` build the empty payload when it catches `DashboardsNoData`. Rejected: a payload invented in a route; but it is the smaller diff, so the owner may prefer it.

#### A.2 Estate route contract [proposal]
Customer wording: "automatic discovery". Read-only, no write, no Core row, no new table. Text fields are **untrusted vendor text** (`name`, `vendor_type`, `external_id`, `parent_external_id`): the page renders them as plain text, never markup.

**Permission and scope.** The summary needs `dashboard.view`, the node list `equipment.view` (owner decision 2026-12-21; seeded migration 017: Administrator, Operation and Technical hold it for all systems, Executive does not, Security and Maintenance hold it only for some systems and so get 403 here). Both are checked by the middleware AND again in the route, fail closed, exactly as `discovery_api._scope`: building-wide scope rows only (a system-restricted role gets 403 `AUTH_FORBIDDEN`); several buildings = the union of the caller's building ids; "all buildings" = no filter; authentication off = reads see everything. A source is in scope when its Core building is in the caller's set (`IngestAPI.source_status(building_ids=scope)`; one source = one building, decision 11). A source outside scope or unknown = 404 `SOURCE_NOT_FOUND` with the same body (no existence oracle). New policy rows: GET `^/api/v1/estate$` -> `dashboard.view` and GET `^/api/v1/estate/<source>/nodes$` -> `equipment.view` in `rbac._POLICIES` (Ahmed's file: notice).

**1. `GET /api/v1/estate`** (summary, no nodes; at most 50 sources per call, `truncated` is true only when more sources the caller may see exist; Ingestion itself caps at 200 [verified]). 200:
```
{ "state": "ok" | "no_sources",          // no_sources = no source is registered in the caller's buildings: honest empty state
  "truncated": false,
  "sources": [ {
    "source": "<source_code>", "building_code": "<Core building of the source>",
    "healthy": false,                    // the single Discovery rule; never_run / retrying / failed / unverified are never true
    "discovery": {"status": "never_run|retrying|failed|unverified|ok", "last_good_run_at", "last_attempt_at", "next_attempt_at", "last_error_code"},
    "classification": "not_run|ok|degraded",
    "run": null | {"run_id", "created_at", "complete", "node_count", "missing_count"},
    "multi_building": false,
    "counts": null | { "building", "floor", "zone", "equipment", "point", "other", "lists_no_points", "unmapped_points", "needs_review", "missing" }
  } ] }
```
A source that never ran: `healthy false`, `run null`, `counts null` (the page says "insufficient data: discovery has not run"). Counts come only from the Discovery public API (`source_health`, `latest_tree`, `proposals`): no SQL, no Core table. Counts are over ACTIVE nodes; `missing` is the Discovery missing count; `other` = folder, source, unknown, unclassified. `needs_review` is null when no classification exists.

**2. `GET /api/v1/estate/{source}/nodes?kind=&limit=200&offset=0`** (`kind` = building|floor|zone|equipment|point|other, else 422; `limit` 1 to 1000). A FLAT page of the physical tree in Discovery's order (by `external_id`); the page builds the hierarchy from `parent_external_id` (no nested payload: 50,000 nodes). The whole tree is read then sliced; the cap is 50,000 nodes (the Discovery cap) [same method as slice 4 `/tree`]. 200:
```
{ "source", "state": "ok" | "no_discovery", "healthy", "discovery": {...as above}, "classification_current": true,
  "run": null | {...}, "total": <after the kind filter>, "limit", "offset",
  "items": [ {
    "external_id", "parent_external_id", "name", "vendor_type",            // untrusted text
    "kind": "building|floor|zone|equipment|point|folder|source|unknown|unclassified",
    "kind_source": "classified|needs_review|rejected|none",
    "proposal_current": true|false|null,
    "proposal_state": "auto_approved|approved|needs_review|rejected"|null,   // null = no proposal, or not current (Dashboards 2.2.0, additive)
    "status": "active|missing",
    "gaps": ["no_data", ...],               // Discovery gap reasons, unchanged codes
    "lists_no_points": true,                // = the Discovery gap `no_data`: the SOURCE lists no points for this node
    "readings": "not_linked"                // step A has no link to Core telemetry; the dashboard states (no_data / unknown) are NOT used here
  } ] }
```
- **Kind:** `kind` is the classification proposal's kind only when the newest classification is for this run (`classification_current`) and the proposal is `auto_approved` or `approved` (`kind_source: classified`). A `needs_review` proposal gives `kind: unclassified`, `kind_source: needs_review`; a rejected one `unclassified` / `rejected`; none or stale `unclassified` / `none`. The safety flag is NOT returned in step A (the later setting, audit line and mark are a separate step).
- **Two different "no data" (never merged in the contract):** Discovery meaning = the node lists no points: field `lists_no_points` and gap code `no_data` (counts key `lists_no_points`). Dashboard meaning = an asset has no recent readings (`status` `no_data` / `unknown` in `/dashboard/overview` and `/dashboard/equipment-health`): never present on estate items. **Open owner question O-A2:** the owner said the asset is "marked no data"; the same words for two meanings can mislead a manager. Proposal for the page text: estate "no data points listed", dashboard "no recent readings".
- Never returned: vendor `path`, tokens, raw snapshot, proposal reason text.
- `state: no_discovery` (never ran): `items []`, `total 0`, `run null`, `healthy false`, status 200 (not 404, as `/gaps`). Errors: 403 `AUTH_FORBIDDEN`, 404 `SOURCE_NOT_FOUND`, 422 (bad `kind`/paging), 503 fixed text (Discovery or database unavailable; no driver text). The route is a plain `def`.
- A missing node (listed before, not in a later complete listing) stays in the list with `status: missing`, never hidden.

**Fail closed for one-building callers (2026-12-21, replaces default O-A5).** Scope is per source, not per node. A caller who does not hold every building sees a source only when `DiscoveryAPI.single_building_run` confirms it (newest classification is of the newest run and found at most one building node). Otherwise it is left out of the summary and its nodes answer the same 404 as an unknown source; the cheap check runs first, so nothing else is read. **Cost:** a source that was never run, was never classified (for example a run stored without `discover_now`), or has a new run not yet classified is hidden from single-building callers until it is classified; callers of every building still see it.

**Unreadable source.** If one source raises a Discovery error the summary still answers: that entry has `healthy false`, `discovery.status unverified`, the fixed code in `discovery.last_error_code`, `classification degraded`, `run null`, `counts null`.

**Fixed 2026-12-22.** `multi_building` also counts building nodes the tree keeps as `missing`, because those are still shown. Cost: a source whose building changes its vendor id then looks like two buildings and stays hidden from one-building callers until the old node is gone.

#### A.3 Empty-site contract [proposal]
Today an empty database makes `_data_extent` raise `NoDataError` ([verified] `dashboard_core.py:303-322`), mapped to `DashboardsNoData` -> **503** "The database has no telemetry or events." (`frontend_api._http`). New rule: **no telemetry and no events = 200 with an explicit empty payload.** A real database failure stays 503 `Database unavailable`.

| Route | Empty site answers (200) | Unchanged |
|---|---|---|
| `GET /dashboard/filters` | `systems` (still listed from `system_types`, `assets: 0`), `buildings` (whatever the `buildings` table holds, maybe `[]`), `data_start: null`, `data_end_exclusive: null` (both fields are already nullable: **no model or OpenAPI change**). One-line change in the DB box: `get_filter_options` catches `NoDataError` around `_data_extent` | scoped callers still get null extents |
| `GET /dashboard/overview` | `window: null`, `systems: []`, `kpis: []`, `incident_bars: []` | 403 on a denied scope; 400 on bad `hours` |
| `GET /dashboard/trends` | `window: null`, `buckets: []`, `events_by_system: {}`, `hvac_avg_temp: []`, `bandwidth_avg: []`, `bandwidth_peak: []`, `top_assets: {labels: [], values: []}`, `access_granted: null`, `access_denied: null`; `bucket_minutes` and `bandwidth_unit` = the values the populated path uses (implementer reads them from `get_dashboard_trends`; not verified here) | same |
| `GET /dashboard/equipment-health` | `window: null`, `items: []` | 400 for an unknown building (that check runs before the data check in Analytics, so it still fires; overview and trends do not check the building at an empty site: accepted, noted) |
| `GET /dashboard/summary` | **not changed** (still 400; the page does not call it) | |

`window: null` is the one documented signal "no telemetry or events stored" (smallest: no new field, so populated bodies and goldens stay byte-equal). Alternative: an extra boolean `no_data` on all four responses: clearer, but it adds a key to every populated body and so changes four goldens.
- **Where:** the Dashboards box catches its own `DashboardsNoData` in `overview`, `trends`, `equipment_health` and returns the constant empty payload (one owner); the DB-box change is the `filters` line only. `/chat` and `/alerts/run` already degrade to "insufficient data" / a limitation ([verified] `chat_reads.py:69,80`, `alerts/impl/pipeline.py:29`); step 4.12 checks the three agree.
- **Response models** (`app/api/operational_response_models.py`): `window` becomes `Window | None` on `DashboardViewOverviewResponse`, `DashboardViewTrendsResponse`, `DashboardViewEquipmentHealthResponse`. The `window` required-ness change is visible in the OpenAPI document.
- **Tests and goldens that would change (not edited here):** `tests/contract/dashboards/test_dashboards_contract.py` (lines ~150 and ~178: the `DashboardsNoData` -> 503 cases for overview/trends/equipment-health become 200 cases; the equipment-health Analytics mapping case changes), the Dashboards Protocol signature snapshot (new methods, version 2.0.0), `tests/fakes/dashboards.py`, `tests/unit/test_response_models_ops_openapi.py` and `test_response_models_ops_characterisation.py` (window optional). Goldens: the existing `tests/characterisation/golden/GET_dashboard_{filters,overview,trends,equipment_health}.json` are recorded on the SEEDED database, so they should stay byte-equal (that is the proof that populated bodies did not change); NEW goldens would be needed for an empty database and for the two estate routes (`tests/characterisation/routes/route_cases.py` rows, `test_route_list.py` route list). Recording = the owner's decision. `frontend/contract/openapi.json` is a generated artifact, not tested [verified: no test reads it]; the frontend team regenerates it.
- **Static page (Ahmed's file `app/dashboard/static/dashboard.html`): notice, not edited.** `loadDashboard` (~lines 1005-1060) reads `summary.window.from` straight away: with `window: null` it throws and the catch writes "Could not load dashboard data (...). Check that the API and the database are running and that the database contains data." The page must test `summary.window === null` (and `trends.window`, `health.window`) and show a plain "No data yet" state instead; the filters loader (~lines 1114-1130) needs the same check for null `data_start`.

#### A.4 Client-install database without the seed [proposal]
[verified] `db/init/anzma_schema_and_seed.sql` is one file (CRLF, 276 lines): schema in a first transaction (lines 1-131), then a second transaction that inserts **reference data**, **demo data** and a check block. `alert_rows.py:2` calls the file "authoritative"; 14 test files and the compose file read it.

**Split [proposal].** Two files in `db/init/`, replacing the single one (no second copy that can drift):
- `anzma_schema.sql` = the schema transaction + the **reference data** + the sequence resets of the reference tables. Reference data that stays (needed with no demo data at all): `system_types` (5 rows; [verified] a CHECK limits the codes, `role_scopes.system_type_code` has a FK to `system_types(code)` in migration 017, migration 014 and the chat views 004 join it, and `/dashboard/filters` lists systems from it), `metric_types` (8), `event_types` (12; 014 adds 4 more), `metric_type_system_compat`, `event_type_system_compat` (including the heartbeat row for every system).
- `anzma_demo_seed.sql` = `buildings` (2), `locations` (6), `assets` (12), the 78-hour telemetry, heartbeats, incident-style events, the sequence resets of those three tables and the closing check queries. It is the ONLY file with the `extract(epoch FROM now())` anchor the characterisation tests pin.
- Tables that are demo-only: `buildings`, `locations`, `assets`, `telemetry_records`, `event_records`. Everything else is empty after both files anyway.

**Compose [proposal].** Base `deploy/compose/docker-compose.yml` mounts `anzma_schema.sql` as `01-schema.sql` and **no seed** (a client install). A new overlay `deploy/compose/docker-compose.demo-seed.yml` adds `../../db/init/anzma_demo_seed.sql:/docker-entrypoint-initdb.d/01b-demo-seed.sql:ro` (the name sorts after `01-schema.sql` and before `02-incidents.sql`, so migrations 003-012 still run on seeded data, as today). The seed is opt-in for our test stack and the demo. Existing database volumes never replay init files [verified in docs], so a running deployment is not changed.

**What relies on the seed today and must change** (all [verified] by search, 2026-12-21; the test/runner part is [assumed] where marked):
| Where | Relies on | Change |
|---|---|---|
| `deploy/compose/docker-compose.yml:18` | mounts the one file | mount the schema only |
| `deploy/compose/docker-compose.test.yml` | the runner database `anzma` is built by the base mount and used by groups A_main, A_sql1-3, A_e2-A_e5, A_g3 in `scripts/test/in_container.sh` (lines 54-64) [assumed: not every test in those groups needs the seed; not checked] | add the seed mount (`-f docker-compose.demo-seed.yml` in `scripts/test/run_integration.sh` line 17 is the smallest) |
| `deploy/compose/docker-compose.runtime-e2e.yml`, `tests/e2e/` | [assumed] may rely on seeded buildings/assets; not read | check; add the overlay if it does |
| `scripts/install_demo.ps1` | demo install uses the base file (line 21) | add the seed overlay: the demo opts in |
| `tests/characterisation/conftest.py:84`, `tests/characterisation/chat/chat_support.py:61` | read the file and replace the `now()` anchor | read schema then seed; the replace applies to the seed text |
| `tests/integration/`: `test_frontend_api`, `test_day2_integration` (:23), `test_data_integrity` (:27 `SEQUENCE`), `test_event_catalogue_migration` (:49), `test_tool_runner_sql`, `test_identity_mappings_sql`, `test_maintenance_candidates_sql`, `test_devices_offline_frequency_sql` (:50), `test_doors_after_hours_sql` (:42), `test_envelope_evidence_validation` (:39), `test_building_code_migration` (:34); `tests/scenarios/e2e_s1.py` | build a throw-away database from the one file | build it from both files, in order; the `base` step becomes two steps |
| `scripts/apply_migrations.py:58-62,140` | `_register_seed_building_codes` fills codes of the 2 demo buildings | stays (it does nothing on an empty `buildings`); docstring points to the seed file |
| `scripts/state_parity_report.py` | "run on the seeded database" | no change; documented as seed-only |
| `app/boxes/db/impl/alert_rows.py:2`, `analytics/impl/operations/integrity_rules.py:148` | comments naming the file | one-line comment update (DB box / Analytics: no logic) |
| docs naming the single file (README, DATABASE_BASELINE, DEPLOYMENT_STANDARD, DAY2 handover, SIMULATOR_DESIGN, ...) | text only | update in the docs step; `docs/reviews/` and checkpoint evidence are history: not edited |
| `/chat/questions` fixed demo dates (G-35, `chat/impl/answers.py:717-718`: 2026-11-01..07) | seeded dates | not changed in step A; on a no-seed install those suggested questions return nothing: notice (A.5) |

**Gap found [verified]:** with no seed, `buildings` is empty, and nothing in `app/` or `scripts/` creates a building (the only `INSERT INTO buildings` outside the seed is the example `deploy/examples/g4_second_building.sql`). `scripts/provision_runtime_source.py` refuses an unknown building and `data_sources.building_id` is NOT NULL, so a client install could not register its first source. **[proposal]** one small admin script `scripts/create_building.py --code --name` (the style of `create_first_admin.py`), a step in the list below. Open question O-A3: is there another planned path (a setup page, the installer)?

Migrations: no migration needs the demo rows [verified by search of `INSERT`/`FROM` in `db/migrations/`: 014 uses the reference rows only; 013 only checks existing `buildings`]. **Not verified on a database** (no database was touched). The first real check is a disposable `anzma-boxes-*` stack built without the seed.

#### A.5 Notices to Ahmed (the owner sends them; agents never do)
1. **Static dashboard page** `app/dashboard/static/dashboard.html`: handle `window: null` (overview, trends, equipment-health) and null `data_start` as "No data yet" (A.3). Later: the estate panel (who builds it is open, O-A4).
2. **`app/api/frontend_api.py` and `app/api/operational_response_models.py`**: `window` optional on three models; the 503 mapping of `DashboardsNoData` is no longer reached from these four routes (a real database failure is still 503).
3. **`app/boxes/identity/impl/rbac.py` `_POLICIES`**: two new GET rows for the estate (`sources.view`), plus `docs/PERMISSION_COVERAGE.md` and the route-policy coverage test.
4. **DB box**: the schema/seed split of `db/init/anzma_schema_and_seed.sql` (authoritative file), `dashboard_core.get_filter_options` (empty extent), and the test files that read the seed (characterisation conftest, integration tests).
5. **React console** `frontend/` (it exists in the repository, see A.7): `normalize.ts`, `hooks/useDashboard.ts`, `useEquipment.ts`, generated `types.ts` read `window`; they need a nullable `window` and the "no data yet" state.
6. **Hard-coded system lists** (not touched in step A, needed when Discovery decides which systems appear; [verified] places): `config/impl/reference_data.py` `SYSTEM_CODES`; `db/impl/stored_reads.py` `_SYSTEM_TO_UI` and `dashboards/api.py` `SYSTEM_TO_UI` (two copies); `dashboard.html` `SYSTEMS` (line 431) and the filter `<select>` (line 287); `setup.html` system select (line 28); `dashboard_builder_api.py` `ANALYTICS_SYSTEMS`; the `system_types` CHECK. The owner said 3 places; I found 6 to 7.
7. **Chat demo dates (G-35)** `chat/impl/answers.py:717-718`: unchanged now; they return nothing on a client's data.
8. **Ingestion**: untouched (only its existing `source_status` read is used). No Core row is written.

#### A.6 Risks, and what step A deliberately does not do
- **Not done:** no write path, no Core rows from approved results (step B: needs a new owner decision on who owns the write path and a notice); no `system` field in Discovery; no metrics mapping; no link from a discovered asset to Core telemetry (so `readings: not_linked`); no "auto-confirm safety items" setting, no audit line "(safety item)", no dashboard mark (a later step); no chat estate tool unless the owner says yes; no gap states `unsupported` / `source_silent` (the engine has no signal; separate step); no demo data on a client install; no change to the connector or ingestion.
- **Risk, known:** until the later safety step, safety-flagged nodes are shown like any other node; with owner decision 7 reversed for this stage a mislabelled fire/life-safety/access-door asset can look confirmed (already recorded above). The estate does not return the safety flag, so the page cannot mark it yet.
- **Risk:** two meanings of "no data" (A.2). **Risk:** `window: null` is a contract change for every consumer of the dashboard routes (static page, React console). **Risk:** a no-seed client install cannot register a source until a building exists (A.4). **Risk:** reading a whole tree (up to 50,000 nodes) per request, and up to 50 trees for the summary: acceptable for few sources, revisit with an index or a stored summary if slow (shortcut). **Risk:** nothing here was run on a database; the SQL and the compose split are unverified until the disposable-stack step.

#### A.7 Conflicts between documents and code found (shown, not resolved)
1. `CLAUDE.md` says "The React + TypeScript console from the v0.2 plan does not exist yet"; the repository has a tracked `frontend/` React console (490 tracked files [verified `git ls-files frontend`]) whose hooks call `/dashboard/overview` and `/dashboard/equipment-health`. Which one the manager sees is an owner decision.
2. Line endings [verified by byte count]: the design doc, the work order and `BLACK_BOX_ARCHITECTURE.md` are LF; `PERMISSION_COVERAGE.md` and `db/init/anzma_schema_and_seed.sql` are CRLF. The two split SQL files keep CRLF (git warns about LF/CRLF conversion on the design doc: a working-copy note, not a content problem).
3. Owner decision "reuse `sources.view`" versus the seeded roles: [verified migration 017] only the `Technical` role (and the administrator) holds `sources.view`; `Executive` and `Maintenance` hold `dashboard.view` without it (the role list in migration 017 has one `sources.view` hit). A manager with a normal role would get 403 on the estate. Owner question O-A1.
4. The discovery routes doc says the `healthy` word has one meaning and lives in `/gaps`; the dashboard also uses `status` words (`no_data`, `unknown`) for another idea. The estate keeps them separate (A.2); no document disagrees, but the same label "no data" is used for both in the owner's wording (O-A2).

#### A.8 Open questions for the owner
- **O-A1** Permission: keep `sources.view` (managers with Executive/Maintenance roles cannot see the estate) or use `dashboard.view` with the same building-wide rule? Proposal: `dashboard.view`; I followed your decision (`sources.view`) in the contract above.
- **O-A2** Wording of the two "no data" marks (A.2).
- **O-A3** Who creates the first building on a client install (`scripts/create_building.py` proposed).
- **O-A4** Who builds the manager's estate panel: the static dashboard page (Ahmed), or the React console?
- **O-A5** `multi_building` source: show the whole tree to a one-building caller, or only to all-building callers (security review).
- **O-A6** Dashboards 2.0.0 (MAJOR, box-level empty payload) or MINOR with the empty payload built in `frontend_api.py`? Matrix edge `dashboards -> discovery`: yes or no?
- **O-A7** Goldens: record the new empty-site and estate goldens (owner decides recording, as always).
- **Step A decisions (Amr, 2026-12-21; answers to O-A1, O-A3, O-A4, O-A6):** the estate routes need `dashboard.view` (not `sources.view`: Executive and Maintenance hold it, only Technical holds `sources.view`), with the same building-wide scope rule; the manager's estate panel is a panel in the static dashboard page (notice to Ahmed first), React console later; the first building on a no-seed client install is created by a small operator script `scripts/create_building.py`; the empty-site fix is Dashboards 2.0.0 (MAJOR). Still defaulted, not asked: O-A2 wording ("no data points listed" for the estate, "no recent readings" for the dashboard), O-A5 (a multi-building source: show the tree only to callers scoped to all its buildings; security review decides), O-A7 (new goldens recorded only with the owner's OK).
- **Safety auto-confirm applies to every client (Amr, 2026-12-21, replaces 'default OFF in production' in the three safeguards):** the same behaviour for any client: safety items are auto-confirmed. The audit line ('auto-approved by discovery (safety item)') and the dashboard mark ('auto-confirmed, not checked by a person') stay. The rule lives in ONE place, the Discovery box (classification), so a later change or a stricter safety rule is an edit in that box only. The CEO blueprint (Self-Service Blueprint section 5: 'require customer approval for ambiguous or safety-relevant mappings') says otherwise: recorded by the spec check on 2026-12-21 as a known conflict, owner decision stands, a CEO waiver is the owner's to ask for. The classification rule is built (next line).
- **Built (Discovery 1.7.0, 2026-12-21):** the classification rule only: `classify.state_for` (`SAFETY_ALWAYS_REVIEW = False`), audit line 'auto-approved by discovery (safety item)', `safety` flag kept; a safety item below 0.85 or fuzzy-matched still needs review. Migration `030_discovery_safety_auto_approved.sql` drops the 029 CHECK so such a row can be stored (not yet run on a database when written). Not built: the dashboard mark.

## Owner direction, 2026-12-22 (Amr): no built-in word list; the connector says what things are

**Status: built 2026-12-23 (`../connector-labels/spec.md`, stages 1-7).** Replaces the fixed classification rules (`classification-rules.md`), the five fixed dashboard systems and the review queue where they conflict.

- Source of data: the CLIENT's system, read by its connector. Discovery never reads the client database itself and takes everything the connector hands it.
- The connector says what each item is and which system it belongs to, in the source's own words, and flags safety items. Discovery has no word list. Unlabelled items are shown as such, never hidden. Safety items stay automatic.
- Tree: **Building -> Floor -> Room (where named) -> System -> Device**. Per floor: how many systems and devices. Items with no room sit directly under the floor. ('Device' is what Amr first called 'vendor': the thermostat, card reader, detector; a system is Access control, Fire alarm, BMS/HVAC; 'vendor' means the maker company.)
- Items the connector cannot place in the tree go to a list where an engineer places them.
- Building and floor numbers: the client's own numbers first; Anzma assigns one only when the source has none.
- Dashboard: one section per system found; a system not found does not appear.
- Known consequences, not yet planned: the connector contract (`inventory/1.2`) has no system, room/floor type, safety or number fields; database, chat and dashboard code assume five system types (partly Ahmed's areas: notice first).
