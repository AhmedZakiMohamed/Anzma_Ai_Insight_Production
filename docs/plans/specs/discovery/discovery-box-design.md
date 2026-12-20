# Discovery box: design (draft v1, 2026-12-17)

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
   - **Missing:** a node that disappears is kept and marked `missing`. `run.missing_count` = all nodes currently marked missing; `diff.missing` = nodes that went missing in that run.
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

Not decided yet: node-kind vocabulary, matching to existing buildings (one building per source today), scope rules for the tree routes, retention, chat tool, MQTT listen window, which databases first. EBO phase position waits for the new plan from the owner's meeting.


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
| `AuthFailed` | `401` | retry; repeated: WARN log with the fixed code (a rotation window is expected) |
| `RateLimited(retry_after)` | `429` (limiter or `DISCOVERY_TOO_SOON`) | retry, wait the larger of 5 min and `Retry-After` (cap 15 min) |
| `Unreachable` | connect error, timeout, `409` (`INSTANCE_NOT_READY`, `INSTANCE_BUSY`, `DISCOVERY_RUNNING`), `502 SOURCE_UNREACHABLE` / `SOURCE_ERROR`, `504`, `5xx` | retry |
| `BadResponse` | not JSON, wrong type, missing or oversize length, redirect, unexpected shape | retry; repeated: WARN log |

### 4. `HttpConnectorGateway` rules [proposal unless marked]
* Sync `httpx.Client(follow_redirects=False, trust_env=False)`, the options of the existing runner client; note that client is `httpx.AsyncClient` [verified `app/api/connector_setup_api.py:101`]. A redirect is `BadResponse`.
* **Fixed URL from config only:** `ANZMA_DISCOVERY_RUNTIME_URL` must be `http://` plus a loopback host (shared namespace); anything else is `InvalidSetting`. The gateway builds only `<base>/v1/instances/<id>/discover`; `instance_id` must match `^[a-z0-9][a-z0-9_.-]{0,63}$`. No URL, host or path ever comes from a request, a database row, the runtime's reply or the source system (SSRF stance: one fixed target chosen by the installer). TLS and certificates are not part of this link (shared namespace); a remote runtime would need that design later.
* **Bounded reply:** connect timeout 5 s, total deadline `ANZMA_DISCOVERY_TIMEOUT_SECONDS`; the cap is the 32 MiB constant; requires `Content-Type: application/json`; a missing or too-large `Content-Length` is refused BEFORE reading; read in chunks with a running counter, abort at the cap (streaming, never an unbounded `response.json()`); `json.loads` rejecting `NaN`; top level an object with `snapshot` an object.
* **Token never logged:** read from its file at each call, held in one local variable, sent as `Authorization: Bearer`, never stored on the object, in `repr`, exceptions, logs or settings. A failed file read is `NotConfigured` naming the variable, not the path. Log lines carry route label and status only.
* **Read-only by shape:** one method, one `POST` that starts a read.

### 5. Trusted-path checks and what is untrusted [proposal]
Before storing, Discovery enforces: `scope == local_server`; `evidence_origin == live_customer_site`; `connector_id` equals the one expected for that instance; `generated_at` not later than now plus 5 minutes. A failure is `SNAPSHOT_REJECTED`, nothing stored. [open O3: a simulator-backed stack also says `live_customer_site`; the strict rule stays until the owner says how to tell it apart.] The tree is SENSITIVE and every name, path and type in it is untrusted vendor text: it is never logged, never put into a prompt, and shown only escaped. The deny list of personnel and security object types and the BACnet `address` removal are done in the adapter (SDK README).

### 6. Config box settings and the source map [proposal]
New reader `discovery(environ=None) -> DiscoverySettings` and `Settings.discovery` (Config **2.2.0 -> 2.3.0**, MINOR) [verified pattern: `ConnectorSettings`, `app/boxes/config/impl/settings.py:396-466`]. Invalid values raise `InvalidSetting` (fixed message naming the variable; no value, path or secret), unlike `ANZMA_RUNNER_URL` which is silently ignored with a warning [verified `_runner_url`]: a half-configured discovery must not look disabled. The token file is read by the gateway, not held in `Settings`; `repr` shows no path.

| Variable | Default | Validation |
|---|---|---|
| `ANZMA_DISCOVERY_RUNTIME_URL` | empty = not configured | `http://` + loopback host + optional port, nothing else |
| `ANZMA_DISCOVERY_TOKEN_FILE` | empty | required when the URL is set; content ASCII, at least 32 characters; a single-file mount (never the runtime secrets volume), never an env value |
| `ANZMA_DISCOVERY_SOURCE_MAP` | empty | `source=instance/connector_id` pairs, comma separated, e.g. `site-a-bms=site-a-ref/anzma.bacnet-ip`; source matches `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`; at most 200; no duplicate source or instance |
| `ANZMA_DISCOVERY_TIMEOUT_SECONDS` | 700 | 60 to 3700, and at least the runtime walk limit + 60 s (the reply transfer is not counted in the walk time; a mismatch makes Core time out every attempt and re-walk the customer's system). Config cannot see the runtime's `ANZMA_DISCOVERY_WALK_SECONDS`, so it checks against the default 600 s (700 >= 660) and the install doc says to raise both together [proposal] |

The reply-size cap is a constant in Core's gateway equal to the runtime's (32 MiB, one value, settled by O2), not a setting.

The source-to-instance link lives in the map [decision 6]: non-secret deployment configuration, next to where the installer already pairs a source with an instance (`docs/RUNTIME_DEPLOYMENT.md` section 4); it also carries the expected `connector_id`. A source with no entry is `not_configured`.

### 7. Public methods added (Discovery **1.1.0 -> 1.2.0**, MINOR)
* `discover_now(source_code) -> DiscoveryRun`: ONE attempt, synchronous, called from the trigger loop or a future route, never from a request thread that must answer fast. Order: (1) if a fetched snapshot is held for this source (a store failed earlier), skip the walk and store that copy; else call the gateway; (2) check (section 5); (3) store; (4) `run_discovery_from_inventory`; (5) drop the held copy. If storing fails after a successful fetch (Ingestion `503`), the copy (at most 32 MiB per source, memory only) is kept and the next attempt stores it WITHOUT walking again. Raises `DiscoveryError` with new fixed codes `404 SOURCE_NOT_MAPPED`, `503 RUNTIME_NOT_CONFIGURED`, `502 DISCOVERY_FAILED` (the gateway `code` in a fixed field), `409 DISCOVERY_IN_PROGRESS` (one attempt per source at a time in a process).
* `discovery_state(source_code) -> DiscoveryState`: plain data, never raises (section 9).
* `sources_due() -> list[str]`: mapped sources that need an attempt now (section 8).

### 8. Triggers and retry [proposal unless marked]
A loop in the app shell ticks every 60 s (constant, like the existing loops) and runs each due source through `discover_now`, one at a time. A source is due when:
* **no run exists for it, even if the runtime is down** [decision 4]; the attempt then fails and retries; or
* its last attempt failed with a retry-class error and 5 minutes have passed (or the larger `Retry-After`).
**Retry is one fixed wait of 5 minutes, repeated** until success; stop-class errors (capability missing, instance not found, too large, snapshot rejected, discovery disabled or token missing, source auth failed) do not retry and are due again only on a trigger or after the configuration is fixed. No schedule, jitter, budget or give-up timer. **Minimum gap:** the runtime refuses a walk until 10 minutes after the END of the last walk (`DISCOVERY_TOO_SOON`); Core just honours it.
Re-running when the client changes a system or something in the dashboard [decision 1]: which Core event or call counts is **[open O4]** and touches the dashboards area, so it is not designed here. Core cannot see the runtime's status (the discovery token has no status view), so a runtime restart is not a trigger. The explicit trigger would be one call into `discover_now` (or a future `request_discovery`), coalesced by the 10-minute runtime gap.

### 9. State, visibility, failure
`discovery_state(source_code)` returns `status`, `last_run_id`, `last_good_run_at`, `last_attempt_at`, `next_attempt_at`, `last_error_code` (a fixed token). `status` is one of:
* `never_run`: no run exists and no attempt has succeeded;
* `retrying`: the last attempt failed with a retry-class error; `next_attempt_at` is set; `last_error_code` shown;
* `failed`: a stop-class error; no automatic retry; `last_error_code` shown (including unsupported);
* `unverified`: a run exists but this process has no success for it (after a Core restart), or the newest run has incomplete nodes (code `INCOMPLETE`; no automatic re-walk, the next trigger does it);
* `ok`: the newest attempt in THIS process succeeded AND the run has no `discovery_incomplete` node. Only then.
A source with no run is never `ok`. While retrying or failed, `latest_tree` keeps serving the previous tree and `last_good_run_at` says how old it is. The source-health node (slice 4, step 4.4) shows this state; slice 2b provides the method only. No `discovery_attempts` table [decision 5]; the residual risk (a Core restart forgets a failure) is covered by `unverified`.

### 10. Versions
Discovery 1.1.0 -> 1.2.0; Ingestion 1.4.0 -> 1.5.0; Config 2.2.0 -> 2.3.0; DB unchanged (no SQL, no migration).

**Step 2b.8 status (2026-12-20):** Ingestion 1.5.0 is built (`trusted_inventory_store`, fakes only). The port in Discovery's `api.py` is `InventoryStore`, passed as `discovery_box(db, inventory_store=)`; the four checks of section 5 are `store_checked` in `app/boxes/discovery/impl/trusted.py` (in Discovery, as section 5 says). `discover_now` and the Discovery 1.2.0 bump are still step 2b.10.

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
