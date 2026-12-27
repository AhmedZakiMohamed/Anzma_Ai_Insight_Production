# Connector runtime: deployment and Core integration

Status of what is proven is in [Verification status](#verification-status) at the end. Read it before relying on any claim here.

The connector runtime (`python -m connectors.runtime`) runs adapter instances (Reference REST, BACnet/IP, MQTT, EBO EWS) on a schedule and
delivers their batches to **Core's ingestion API**: `POST /api/v1/ingest/batches`, contract `1.0`, `Authorization: Bearer <source key>`.
It talks to Core over HTTP only: it imports nothing from `app/` and shares no database or process with Core. It is a different service from
`connectors/runner` (the setup screen's connection-test probe, which sends no data).

```
adapter instance ──batch──▶ HttpCoreSink ──HTTP POST (per-source key)──▶ Core ingest API ──▶ PostgreSQL
 (Site Mapping approved)     retry on 429/5xx/network                      auth, validate,     ingestion_batches,
                             same batch_id every attempt                   idempotent insert   telemetry/event/state records
```

## 1. What you need

**Platform: Linux only.** The runtime needs POSIX file locking for its single-writer state lock (`runtime.lock`) and POSIX file modes for secrets and state. On Windows the modules import (so unit tests can load) but starting a runtime fails closed with a clear error; it never runs without the lock. Run it in the Linux container image.

| Item | Where it comes from |
|---|---|
| Core API + PostgreSQL, migrations applied | `deploy/compose/docker-compose.yml` (`db`, `migrate`, `api`) |
| One Core **source** per data source, its **API key**, and its **asset mappings** | `scripts/provision_runtime_source.py` (section 3) |
| One **instance file** per adapter instance | `ANZMA_RUNTIME_CONFIG_DIR` (section 4) |
| Secret files: Core key per source, vendor credentials, operator token | `ANZMA_SECRETS_DIR` (section 2) |
| For BACnet/MQTT/EBO: an **approved Site Mapping** file | the adapter's own mapping workflow (an unapproved mapping stops the instance before any source is contacted) |

A Core key belongs to exactly **one source**. The runtime therefore resolves the Core key **per instance** (`core_key_ref` in the instance file).
A runtime default key (`ANZMA_CORE_API_KEY_REF`, default `core_api_key`) is optional and is used only by instances without `core_key_ref`.

## 2. Configuration and secrets

Service environment (the compose service `connector-runtime` sets sensible defaults; full list in `phase7-p71-status.md`):

| Variable | Default | Meaning |
|---|---|---|
| `ANZMA_CORE_URL` | `http://127.0.0.1:8000` in compose | Core base URL, `scheme://host[:port]`. HTTPS is required except loopback and the hosts below. In compose the runtime shares the `api` container's network (`network_mode: service:api`), so the name `api` does not resolve there. |
| `ANZMA_CORE_ALLOW_HTTP_HOSTS` | empty in compose | comma-separated non-loopback host names that may use plain HTTP. Loopback needs no entry; across hosts use an `https://` URL instead. |
| `ANZMA_RUNTIME_CONFIG_DIR` / `_STATE_DIR` | mounted volumes | instance files (read-only) / durable state (writable, **must persist**) |
| `ANZMA_SECRETS_MODE`, `ANZMA_SECRETS_DIR` | `files`, `/run/anzma-secrets` | one file per secret reference; `env` mode is for development only |
| `ANZMA_OPERATOR_TOKEN_REF` | `operator_token` | secret reference of the operator-surface bearer token (ASCII, at least 32 characters) |
| `ANZMA_RUNTIME_PORT` / `_BIND` | `18113` / `127.0.0.1` | operator surface. In compose it binds the container's own loopback by default; **never publish it**. For Core use see the last section. |

Secret files (names are the references; contents are the bare value, mode `0400`, owned by the runtime user, uid `10001` in the image):

| File | Content |
|---|---|
| `<source>-core-key` (any name; referenced by `core_key_ref`) | the source's Core API key, written by `provision_runtime_source.py` |
| `operator_token` | at least 32 random ASCII characters: `python -c "import secrets;print(secrets.token_urlsafe(40))"` |
| one file per adapter credential | e.g. the Reference REST `token`, the MQTT `password` |

Rules: a secret is never put in an instance file, an environment variable of the compose file, an image, a log or a command line. Core stores only
a SHA-256 hash of each key, so a lost key cannot be recovered: issue a new one with `--rotate` and revoke the old one with `ingestion_admin.py revoke-key`.
Rotation: write the new file, then `stop`, `reset`, `start` the instance through the operator surface (a stop alone keeps the built connector).

## 3. Provision a source (Core side)

Run once per source, as an operator, against the Core database (same `PG*` variables as `scripts/ingestion_admin.py`):

```
docker compose run --rm --no-deps --user 0 --entrypoint python \
  -v <secrets-volume-or-dir>:/run/anzma-secrets  api \
  scripts/provision_runtime_source.py \
    --source-code site-a-bms --building-code MAIN-TOWER \
    --connector-name reference-rest --connector-version 1.0 \
    --secrets-dir /run/anzma-secrets --owner-uid 10001 \
    --map door-north-01=ACS-RDR-01 --map ahu-03=HVAC-AHU-01
```

It creates the source (or finds it), writes its key to `/run/anzma-secrets/site-a-bms-core-key` (mode 0400, never overwritten, **never printed**),
and maps each vendor id to a Core asset. Re-running it is safe. If the source exists but its key file is missing it stops and tells you to use `--rotate`.
The building must already exist with that `building_code`.

**Asset mapping has two layers, and both must agree.** The adapter's Site Mapping decides which points the adapter reads. Core's identity mapping
(`--map`, `ingestion_admin.py map-asset`) decides which external ids Core accepts for that source. A vendor id with no Core mapping is **rejected**
(`ASSET_UNRESOLVED`) and kept with its payload in `ingestion_rejections`. If that is the only reason, the run still completes and the instance stays
`RUNNING` (so discovery can list the devices); the records are not in the event/telemetry tables until the id is linked and Core replays them (only with `ANZMA_DISCOVERY_CREATE_ASSETS=1`, section 4). Telemetry additionally needs the
metric registered in Core and compatible with the asset's system type, with the canonical unit (`UNIT_MISMATCH` otherwise).
Core's back-date limit (default 90 days, per source `set-backdate-limit`) applies to old timestamps.

## 4. Instance file

`<ANZMA_RUNTIME_CONFIG_DIR>/<instance_id>.json`, read at startup (restart to change). Only references, never values:

```json
{"format": "anzma-instance/1", "instance_id": "site-a-ref", "adapter_id": "anzma.reference-rest",
 "settings": {"base_url": "https://vendor.example.com", "source_code": "site-a-bms", "building_code": "MAIN-TOWER",
              "state_path": "/var/lib/anzma-runtime/state/site-a-ref.sqlite3"},
 "secret_refs": {"token": "site-a-vendor-token"},
 "core_key_ref": "site-a-bms-core-key",
 "interval_seconds": 300, "max_consecutive_failures": 5}
```

Discovery (section 8) also reads two OPTIONAL top-level fields of the instance file (not `settings`, so every adapter can use them): `"source_code": "<Core source code>"`
(without it the discover route answers `409 INSTANCE_NOT_READY`) and `"simulator": true` for a simulator-backed instance, whose snapshot then says
`evidence_origin` `lab_restored_backup` instead of `live_customer_site` (owner decision O3; Core stores only live snapshots unless the test switch below is on). A test install may accept test data (`ANZMA_DISCOVERY_ACCEPT_TEST_DATA=1`). The reference REST adapter is always marked as test data.

**Creating assets from discovery (off by default).** With `ANZMA_DISCOVERY_CREATE_ASSETS=1` (exactly `1`), a successful discovery run and an engineer's placement create or update Core assets, locations and links for the qualifying devices of every source in that building. **A link can never be removed; turning the switch off only stops new writes.** The same switch turns on the replay of earlier refused records (`docs/INGESTION_CONTRACT.md`, "Replay"): after the run, events sent before the link existed appear with their own times, and the alert rules (they run every 60 s over the 30 days before the newest record) may raise alerts for them. The preview does not show them.

**Lab data: use a separate source, or better a separate database.** Records carry no test marker. A source with both a test-data and a live discovery run is never replayed, but a source that sent lab records and only ever ran discovery live cannot be told apart.

Records the replay refuses are logged as a warning (`anzma.ingestion`: source, count, batch id). Read them with `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`:

```sql
SELECT r.record_index, r.record_type, r.external_id, r.reason_code, r.message
FROM ingestion_rejections r JOIN ingestion_batches b USING (ingestion_batch_id)
WHERE b.batch_id = '<batch id from the warning>' ORDER BY r.record_index;
```

Before turning it on:

1. Run discovery with the switch empty.
2. Read the preview, once per building (it writes nothing): `docker compose exec api python scripts/preview_assets.py --source <any source_code of the building>`. It lists what would be created and, for every other device, why not. **Check that every building each source serves is listed:** Core cannot tell that a building is missing when the connector account cannot see it, and links can never be removed. Run it at a quiet time: while it runs, mapping a device by hand waits and a real creation is skipped after 5 s; a preview of test data also makes every new discovery run wait.
3. Set `ANZMA_DISCOVERY_CREATE_ASSETS=1` and recreate **both** services: `docker compose --profile runtime up -d api connector-runtime` (recreating `api` alone leaves the runtime on the old network, unable to reach Core). Assets appear after the next discovery run or placement. **Nobody has to click for that to happen:** with discovery configured, Core checks every 60 s for due sources, and a restart of the connector runtime triggers new runs. So read the preview before this step.

A failure to create assets does not fail discovery; it is logged as a warning (`anzma.discovery`, a fixed code). Successful counts are not shown in the `api` log; run the preview to see what now exists. **It is not retried by itself**, because a healthy source is not due again: press discover-now, place an item, or restart the connector runtime.

The request waits for the creation. A locked table adds about 5 s. Creations run one at a time, so a request can also wait for the one before it, and a very large first run takes longer (not measured).

`source_code` and `building_code` in `settings` must match the provisioned source. Adapter settings are in each adapter's registration module
(`connectors/<adapter>/registration.py`).

**Client database (PostgreSQL, asset list only; tested against a fake connection only).** The `anzma.postgres` instance needs two
client-made views and a read-only account: install note and sample SQL in `connectors/postgres/README.md`.

**MQTT discovery (optional; tested only against the in-process simulator).** Add two `settings` to the `anzma.mqtt` instance:

| Setting | Value |
|---|---|
| `topic_layout` | the site's topic tree, one placeholder per whole level, e.g. `site/{floor_number}/{room}/{system}/{device}/{point}`. Placeholders: `{building}` or `{building_number}`, `{floor}` or `{floor_number}`, `{room}`, `{system}`, `{device}`, `{point}`; other levels are literal text. `{device}` is required, `{point}` is last, places come in that order, `{system}` is before `{device}`, and a layout with no literal level needs three levels |
| `discover_seconds` | listen window, 1 to 300, default 60. The instance does not poll while it listens |

`source_code` must be set on the instance. Limit the broker account to subscribe on the layout's prefix, and leave levels that name people out of
it. A listing is always reported incomplete: a topic that stays quiet in the window is not seen. Restrict publish rights under that prefix at the
broker too: any topic published there becomes an item.

A building can hold 50,000 discovered items across all its sources, missing items included; past that its tree stops loading.

**Size and clearing (MQTT and database discovery; reasoned from the walk's 0.1 s pause per device, not measured).** The practical limit is about
6,000 devices with points at the default 600 s walk, and less for MQTT, whose listen window counts in the walk. For a larger site raise
`ANZMA_DISCOVERY_WALK_SECONDS` (runtime, at most 3600) and Core's `ANZMA_DISCOVERY_TIMEOUT_SECONDS` (at least 60 s more). Nothing is cleared
yet: items kept from a wrong MQTT layout or from removed devices stay active, and so do items removed from a database source while a bad row
keeps its listing incomplete. A run whose listed and kept items exceed 50,000 nodes is refused and the last good run stays.

## 5. Start it

```
docker compose --profile runtime up -d --build          # db, migrate, api, connector-runtime
docker compose logs connector-runtime                   # "runtime running: N instance(s) loaded"
docker compose exec connector-runtime python -c "import json,urllib.request;t=open('/run/anzma-secrets/operator_token').read().strip();print(urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:18113/v1/instances',headers={'Authorization':'Bearer '+t})).read().decode())"
```

The status shows each instance's state, failure count and last error **category** (never the vendor's message or a secret). Operator actions
(`start`, `stop`, `reset`, `test-connection`) are `POST /v1/instances/<id>/<action>` with the same token.

**Wrong-token limit.** After 5 wrong tokens within 60 s from one client address, the operator API answers `429` with code `OPERATOR_AUTH_RATE_LIMITED` and a
`Retry-After` header (seconds) until the window passes, even for the right token. The counter is in memory, per container (a restart clears it).
Accepted trade-off: inside the container every local process shares `127.0.0.1`, so a local process can lock the operator out for 60 s, and behind a proxy
all callers look like one address. If client-certificate verification (operator mTLS) is on, the Dockerfile `HEALTHCHECK` has no client certificate and the
container will report unhealthy: use another health mechanism in that mode.

## 6. How delivery behaves

* **One attempt plus two retries** per batch (waits 1 s, then 2 s; a `Retry-After` up to 8 s is honoured) for HTTP 429, 5xx, connection errors and timeouts.
  Every attempt sends the **same bytes, so the same `batch_id`**: Core answers a repeat with an idempotent replay (`Idempotent-Replay: true`), so a retry
  cannot create duplicate rows.
* 401/403 (key unknown, revoked or lacking scope) are **never retried**; the instance's circuit opens (`FAILED`) until an operator
  fixes the cause and runs `reset`. 400/422 are never retried either (with the outbox, that batch is quarantined and the queue continues; see below). Retryable failures back off (1, 2, 4, 8 s) and open the circuit after `max_consecutive_failures`.
* A batch is delivered only if Core reports **zero rejected records**, or every rejected record is `ASSET_UNRESOLVED` and the transaction committed (Core keeps
  them; a warning with the count is logged). Otherwise the run fails (`CORE_REJECTED`).
* The circuit state and last success time survive a restart. The state directory must therefore be a persistent volume.
* **Durable outbox (BACnet/IP, MQTT, EBO EWS; built, tested offline only).** Every batch these adapters build is written to disk in
  `<state dir>/outbox/<instance_id>/pending/` (atomic write, mode 0600, readings only, never a credential) before Core is called, and is removed only after Core
  accepts it. After an outage or restart the queue is re-sent oldest first with the **same bytes and `batch_id`** (an idempotent replay; Core is not claimed to be
  exactly-once), at the start of each interval and after each new batch, so it drains even when an interval reads nothing. A batch built while older data waits is
  marked `delivery_mode: BACKFILL` before its first send (the first batch of an outage keeps `LIVE`: changing it later would make Core answer `409 BATCH_ID_REUSED`;
  Core freshness uses `observed_at` either way). Batches over 5000 records or 5 MiB are split into new batches before they are stored.
  * **Limits per instance:** 72 hours of data and 1 GiB (`outbox_max_hours`, `outbox_max_bytes` in the instance file; hours must be at most 2160, bytes at least 1024). When
    either is exceeded the **oldest** batches are dropped and every record is counted (`dropped_records`, also sent in `source.connector_status` of later batches). A full
    buffer therefore still loses the oldest data. Age is counted from the moment the batch was stored.
  * **Core rejects a batch** (4xx such as 422 or 413, or a reply with rejected records, except rejections that are all `ASSET_UNRESOLVED`, which Core keeps): the batch moves to `rejected/` (newest 50 kept; the reason category is in the
    file name) and is counted (`quarantined_batches`); the rest of the queue continues. **Transient errors** (429, 5xx, timeout) keep the batch and stop that drain.
    401/403 or a protocol error keep the batch and fail the run as before (circuit opens).
  * **Status** (`outbox` per instance): buffered batches/records/bytes, oldest age, dropped and quarantined counts, last drain error category, the two limits. No batch id,
    record or payload text.
  * It stores only readings already taken. Vendor history that was never read is not recovered, and the single-writer `runtime.lock` is what keeps a second process out.
  * Reference REST is not wrapped: it keeps its own checkpoint and outbox.
  * Not verified: the real Linux lock path and a real Core outage (tests use a fake sink and clock).

## 7. Tests

* Offline (no Docker): `python -m pytest tests/unit -k "runtime or bacnet_runtime or mqtt_runtime or ebo_sync or ebo_history or core_delivery"`.
  These use loopback HTTP to a **stub** Core (`FakeCore`); they do not prove integration with the real Core.
* Real Core + PostgreSQL (needs Docker; builds the images; about 5 minutes; disposable project, torn down at the end):
  `ANZMA_RT_E2E=1 python -m pytest tests/e2e/test_runtime_core_e2e.py -q -s` from the repository root.
  It brings up Core and PostgreSQL, provisions three sources, **stops Core**, starts the runtime, brings Core back, and verifies: recovery without
  duplicates; the 11 fixture events persisted once; a replay of a batch through the real API; an unmapped source whose records Core rejects and keeps while the instance stays running; an unknown key
  refused with 401; circuits restored after a runtime restart; no secret in any log.
  It generates every secret per run, publishes only one random `127.0.0.1` port and never touches another Compose project or database.

## 8. Discovery call (slice 2b: runtime side BUILT in steps 2b.4 to 2b.6; compose changes NOT RUN)

Written before the code (step 2b.1, small design chosen by the owner 2026-12-20). Built since then in `connectors/runtime` (`discovery.py`, `operator_api.py`; tests `tests/unit/test_runtime_discovery_*.py`, fake connector only, no vendor system and no Docker run); where the code differs from the text below, the text was corrected. Labels: **[verified]** read in code or a doc (file named), **[decision]** owner decision, **[proposal]** my choice with the reason, **[open]** needs the owner (question text: `docs/plans/specs/discovery/discovery-box-design.md`, "Open questions").

### 8.1 What it is, and the rules
Core's Discovery box asks the runtime to read the tree of one instance's source system and gets the `inventory/1.2` snapshot in the same reply: ONE blocking route, no job, no polling. [decision]
* Read-only: the walk calls only the adapter's `discover_nodes` and `discover_points` (capability `discovery.raw_tree`, `connectors/sdk/README.md`). No write, acknowledge or control call exists on this path. [decision]
* Passive: the runtime never classifies a node. [decision]
* Memory only: the tree is never written to disk or a log. It is SENSITIVE (device names, layout, network structure) and node names are untrusted vendor text. [proposal]
* No vendor text, host, node id, node name or path in any error, status or audit line: fixed sentences per code. [verified rule today: `operator_api.py` docstring]

### 8.2 Tokens
| | Operator token (today) | Discovery token (new, [decision]) |
|---|---|---|
| Reference | `ANZMA_OPERATOR_TOKEN_REF`, default `operator_token` [verified `service.py:53`] | `ANZMA_DISCOVERY_TOKEN_REF`, default `discovery_token` |
| Valid on | every route as today, plus the discover route [open O1, recommended yes] | ONLY `POST /v1/instances/{id}/discover`. `GET /livez` stays unauthenticated and needs no token (`operator_api.py:3,221`); a builder must not add auth there. Its body is `{"status": "ok", "started_at": <ISO UTC process start or null>}` and nothing else: Core uses `started_at` to re-run discovery after a runtime restart |
| On any other route | unchanged | `403 TOKEN_SCOPE_DENIED` (general rule for other routes; not an error of the discover route) |
* Both are ASCII and at least 32 characters (`MIN_TOKEN_LENGTH`, `service.py:32`). The service refuses to start when they are equal (`ServiceConfigError`, names the variables, never a value). [proposal]
* The handler compares the supplied bearer value against BOTH secrets with `hmac.compare_digest` on every request (no early exit) and gets a role or none. Authentication stays first on every path (as `do_GET`/`do_POST` do today, `operator_api.py:226,240`); no role = the existing wrong-token path (limiter, `401 OPERATOR_AUTH_INVALID`; the code name is kept). A `403` does not count as a wrong-token failure. The limiter is unchanged (5 wrong per 60 s per client address, `operator_api.py:36-37`). [proposal/verified]
* No reduced status view for the discovery token: it cannot read `GET /v1/instances`. [decision]
* Missing token file = discovery DISABLED: the discover route answers `503 DISCOVERY_DISABLED` after authentication (the operator token still passes auth); an operator-only install behaves as today. This is a stop-class error for Core. [proposal]
* Rotation: write the new file for the runtime and for Core, restart the runtime (read at start, `service.py:296-299`). Generate like the operator token (section 2).
* This is two fixed roles, NOT item A5 (named tokens, `phase7-p72-plan.md:53`, not authorised, [verified] `phase7-p72-slice1-status.md:4`). [open O6, confirm]

### 8.3 The route
`POST /v1/instances/{id}/discover`. **Matching [verified, corrects an earlier draft]:** the existing `_INSTANCE_PATH` (`operator_api.py:41`) DOES match this path (`discover` fits `[a-z-]+`) and `do_POST` then answers 404 only because `discover` is not in `ACTIONS` (`:237`). The discover route must therefore be matched BEFORE that check, handled by its own function, and `discover` must NOT be added to `ACTIONS` (so it never reaches `RuntimeService.action`).
* Request: no parameters. A missing `Content-Length` is read as 0 [verified `_drain`: `headers.get("Content-Length","0") or "0"`, `:210`]; only an invalid one is `411 LENGTH_REQUIRED`; a body must be empty or exactly `{}` (else `422 REQUEST_INVALID`); over 1024 bytes `413 REQUEST_TOO_LARGE`. The caller cannot widen a walk. [proposal]
* `200`, `Content-Type: application/json`, `Cache-Control: no-store`, body `{"snapshot": {<inventory/1.2 body>}}`. The snapshot's own `complete` and `blocking_issues` say whether the walk was complete; an empty supported tree is a valid snapshot with 0 nodes (unsupported is `422`, never an empty answer).
* Errors, body `{"detail": {"code", "message"}}` [verified `_error`, `:181`]; messages fixed, no detail:

| Status | Code | When | Core handling |
|---|---|---|---|
| 401 | `OPERATOR_AUTH_INVALID` | no or wrong token | stop (a retry feeds the lock-out limiter) |
| 429 | `OPERATOR_AUTH_RATE_LIMITED` | limiter lock-out (`Retry-After`) | retry after `Retry-After` |
| 404 | `INSTANCE_NOT_FOUND` / `NOT_FOUND` | unknown instance / malformed path | stop |
| 409 | `INSTANCE_NOT_READY` | instance not `RUNNING`, connector not built, or no `source_code` setting [assumed: not checked for every adapter] | retry |
| 409 | `INSTANCE_BUSY` | the instance's own scheduled run is in flight (the walk takes the same one-at-a-time slot, `Instance._busy`, declared `lifecycle.py:84`, checked at `:226`, `:243`, `:299`) | retry |
| 409 | `DISCOVERY_RUNNING` | a walk of this instance is already in progress; message fixed, no body detail | retry |
| 411, 413 | `LENGTH_REQUIRED`, `REQUEST_TOO_LARGE` | body rules above | stop (bug) |
| 413 | `DISCOVERY_TOO_LARGE` | over 50,000 nodes, 200,000 points or 32 MiB | stop |
| 422 | `CAPABILITY_MISSING` | descriptor lacks `discovery.raw_tree` | stop |
| 422 | `REQUEST_INVALID` | body not empty or `{}` | stop (bug) |
| 429 | `DISCOVERY_TOO_SOON` | less than 10 min since the END of this instance's last walk (`Retry-After`) | retry after `Retry-After` |
| 502 | `SOURCE_UNREACHABLE` | source unreachable, timed out or rate limited (SDK categories connection, timeout, rate limited) | retry |
| 502 | `SOURCE_AUTH_FAILED` | source refused the read-only account (authentication, authorization) | stop (retrying could lock the customer's account) |
| 502 | `SOURCE_ERROR` | any other classified source failure | retry |
| 503 | `DISCOVERY_DISABLED` | no discovery token configured | stop |
| 504 | `DISCOVERY_TIMEOUT` | walk limit reached; no partial snapshot is returned | retry (Core tries again after the fixed wait) |

### 8.4 The walk and the snapshot
* One walk at a time across the whole runtime (a second request, for any instance, is `409 DISCOVERY_RUNNING`). Pages of `discover_nodes` with limit 200 (adapters allow 1000, [verified `connectors/bacnet_ip/connector.py:33`, `connectors/ebo_ews/connector.py:23`]); for each node with `holds_points` true, `discover_points` if the descriptor declares `discovery.points` (BACnet and EBO do [verified]); otherwise the snapshot carries `incomplete_reason:points_not_listed` (without points every node would look "no data").
* **Limits:** walk time 600 s (`ANZMA_DISCOVERY_WALK_SECONDS`, 30 to 3600); 50,000 nodes and 200,000 points (Core's validator caps, [verified `app/boxes/ingestion/impl/inventory.py:33-34`], constants); reply 32 MiB (constant). The 32 MiB is reasoned, not measured [assumed]: a node is about 250 to 450 bytes of JSON and a point about 250, so 50,000 nodes is 12 to 22 MiB and the point cap alone would be about 50 MiB; a site over the byte cap is `DISCOVERY_TOO_LARGE`, never silently cut. Test 3 measures it.
* **Request-rate ceiling:** the walk waits at least 100 ms between its own adapter calls (at most 10 calls per second from the runtime; requests the adapter makes inside one call are not paced) [proposal; the adapters' own limits not re-read].
* **Minimum gap:** a new walk is refused (`429 DISCOVERY_TOO_SOON`) until 10 minutes (or the walk limit, if that is longer) after the END of the instance's last walk, whatever its outcome (memory only; a restart clears it). It protects the customer's system from a retry storm. [proposal]
* The walk checks the instance's stop signal between pages; a stop of the instance during the walk ends it with `409 INSTANCE_NOT_READY`. A failed page or one node's failed point list does not fail the walk: it is counted and the snapshot is incomplete (`incomplete_reason:listing_failed`, a count; a failed node page is read again from the same cursor, never skipped); three in a row, or any authentication failure, fail it. A page the adapter marks `complete=false` is counted as `incomplete_reason:source_incomplete`.
* **Sensitive data:** each adapter drops node types on a deny list (personnel, credential and security-user objects, for BACnet the access-user, access-credential and credential-data-input object types as recalled from the standard [assumed: type names not checked in code]) before returning nodes, and BACnet node metadata no longer carries the device `address` (IP and port reveal network layout) unless Discovery needs it (it does not today). Both are tested in `discover_nodes`. [proposal; PARKED by the owner, not part of steps 2b.4 to 2b.6]
* **Snapshot fields**, all fixed by the runtime, none inferred: `inventory/1.2`; `snapshot_id` new `uuid4` per walk; `source_code` from the instance file's top-level `source_code` field (section 4); `connector_id` the adapter id and `connector_version` the descriptor `adapter_version` (match Core's patterns, `inventory.py:48-50`); `scope` `local_server`; `coverage.local` `complete` only if `complete`, else `incomplete`; `coverage.site` `not_assessed`; `evidence_digest` null; `evidence_origin` `live_customer_site` (the runtime reads a live source, never a restored backup; an instance with `"simulator": true` says `lab_restored_backup`, owner O3). Hash from `InventorySnapshotV12.build`.
* Memory: one walk and one reply body per instance at a time, no global limit; instances are few on one site. Peak memory per walk at the caps is not measured [assumed]; measure in step 2b.12. After the reply is written nothing is kept except the end time of the walk.

### 8.5 Audit
One line per `POST` on `anzma.connectors.audit`, from fixed vocabulary and validated values only (never the token, header, raw path, node or vendor value):
`audit event=operator.discover actor=<discovery|operator> action=walk instance=<validated id or -> outcome=<ok|denied|rate_limited|not_found|conflict|rejected|unavailable|failed|error> status=<http status> caller=<sanitised address>`.
Authentication failures and `403` use the existing `operator.auth_failure` event (action `discover`, or the refused route label). `_OUTCOME` (`operator_api.py:43`) gains 403, 422, 502, 503 and 504. [proposal]

### 8.6 Network: Core and the runtime share one network namespace
**SUPERSEDED 2026-12-27 (owner decision).** The deployment does NOT share a network namespace. The runtime stays on the private `operator` network and Core's Discovery calls `https://connector-runtime:18113` (`ANZMA_DISCOVERY_RUNTIME_URL`), trusting `ANZMA_RUNTIME_OPERATOR_CA_FILE`, with certificate and host name verification; set up TLS as in "Operator surface for Core" below. Plain HTTP beyond loopback stays refused. The text below is the earlier design, kept for the record.

[decision] Core and the runtime share one network namespace, so the runtime keeps its loopback-only bind and Core calls `http://127.0.0.1:<runtime port>`. Compose: the `connector-runtime` service sets `network_mode: "service:api"` (it then cannot have its own `networks:` or `ports:`; its port 18113 must not collide with the API's 8000). Nothing changes in `prepare_transport`: plain HTTP beyond loopback is still refused, and no new bind, listener, certificate or TLS setting is needed. The existing health check (`connectors/runtime/Dockerfile:38-40`, `127.0.0.1`) keeps working [verified by reading; the instruction was never built or run, reported in the black-box work order Log 2026-12-17, item 9].
* **Token mount:** Core's `api` service gets ONE read-only file mount, the discovery token only, e.g. `<host file>:/run/anzma-discovery/discovery_token:ro`. The whole runtime secrets volume is never mounted into Core, and the token is never an environment value. The runtime keeps its own secrets mount with both token files.
* **Consequences, stated plainly:** (1) this fits same-site installs (the owner's case); a remote or multi-site runtime needs the TLS-on-internal-network design later. (2) Every process in the Core container can reach the runtime's operator surface on loopback; only the tokens protect it. (3) The limiter sees one client address, `127.0.0.1`, so a wrong token from Core or from an operator exec locks out both for 60 s. (4) Recreating the `api` container recreates the shared namespace; the runtime container must then be recreated too [assumed: standard Compose behaviour, not tested here]. (5) The operator example in section 5 is unchanged (same loopback).
* **Side effects of `network_mode: service:api` [verified compose facts, effects of the mode as documented by Compose, not tested here]:**
  (a) The runtime lives in the `api` container's namespace. A plain RESTART of `api` (it has `restart: unless-stopped`), not only a recreate, can leave the runtime in a dead namespace while its loopback health check (`Dockerfile:38-40`) still reports healthy: the runtime is then silently cut off from Core ingestion and discovery. The runtime must be restarted together with `api`, and the health check must prove Core is reachable from the runtime (for example a request to `http://127.0.0.1:8000/ready`), not only `/livez`. [proposal; step 2b.6 tests a restart]
  (b) `ANZMA_CORE_URL` defaults to `http://api:8000` with `ANZMA_CORE_ALLOW_HTTP_HOSTS=api` (`docker-compose.yml:201-203`); the name `api` will not resolve in a shared namespace. New value: `http://127.0.0.1:8000`; loopback hosts already may use plain HTTP (section 2), so the allow-hosts value is no longer needed for this link. [proposal]
  (c) Port clashes: the runtime e2e override puts the Reference REST simulator on `127.0.0.1:18111` inside the runtime container (`docker-compose.runtime-e2e.yml:22`), which would now be on Core's loopback too. Ports named in the repo are 8000 (Core), 18111 (simulator) and 18113 (runtime): no clash found by reading; any other process in the api container is not checked.
  (d) Reverse direction: runtime processes can now reach Core's loopback. No loopback trust was found in `app/` (checked by the auditor, not by me).

### 8.7 New runtime variables
`ANZMA_DISCOVERY_TOKEN_REF` (default `discovery_token`; unresolved = disabled) and `ANZMA_DISCOVERY_WALK_SECONDS` (600, 30 to 3600). Core's timeout must be at least this plus 60 s (the reply transfer is not counted in the walk time); see the Discovery design section 6. Bad values are a `ServiceConfigError` naming the variable only (pattern of `ServiceConfig.from_env`, `service.py:67-93`).

### 8.8 Trade-offs of the small design
It gives up: a long blocking request (up to the walk limit) that holds one handler thread; any remote runtime (same site only); resume after a lost reply (the walk simply repeats, after the 10-minute gap); and any view of the discovery state from the runtime side (Core shows its own state). In return there is no job store, no polling, no second listener, no certificates and no second route.

### 8.9 Conflicts and consequences (found by reading the code)
1. The runtime binds loopback only and has one shared token (`make_handler` takes one `token`, `operator_api.py:154`): decisions 2 and 3 need the shared namespace and a second secret.
2. `EBO_MAX_NODES` defaults to 5,000 (`connectors/ebo_ews/config.py:113`), below the 50,000 cap; how EBO reports hitting it was not re-read.
3. Core's HTTP route caps a body at 5 MiB (`app/api/ingestion_api.py:127`), this hand-over at 32 MiB. See `docs/INGESTION_CONTRACT.md` section 11.2.
4. **Existing bug, a test requirement for the new route:** for an unauthenticated `POST` with an invalid `Content-Length` (`411` then `401`) or an oversized body (`413` then `401`, `operator_api.py:214-216`), `do_POST` calls `_drain()` (which sends the error) and then `_deny()`: two responses on one connection (`operator_api.py:241-242`). The new route authenticates first and sends exactly one response (`401`) in both cases; fixed in `do_POST` for every POST route and in the write-verb handler (a bad length is answered only for an authenticated caller), tested in `test_runtime_discovery_route.py`.
5. `docs/CONNECTOR_ARCHITECTURE.md` sections 1 and 2 say Core never calls a connector; discovery adds a Core-to-runtime call (amended there).

## Core chat: model host and `CHAT_MODE`

This section is about the **Core API** service (`api` in Compose), not the connector runtime above. Design: `docs/CHAT_CONVERSATION.md`.

| Variable (`.env`) | Default | Use for conversation chat |
|---|---|---|
| `CHAT_MODE` | `router` | `conversation` turns it on. Keep `router` until the owner accepts the live gate results and approves the switch. An unknown value stops the API at start-up. |
| `OLLAMA_MODEL` | `qwen2.5:3b` | `qwen2.5:14b-instruct`, the only model the conversation gate was run on. Conversation mode is not verified on smaller models. |
| `OLLAMA_HOST` | `http://ollama:11434` | `http://host.docker.internal:11434` for Ollama on the Docker host. |
| `OLLAMA_TIMEOUT` | `120` | Leave it. A conversation turn has its own 45 s deadline, checked before each model call. |

**Memory.** The 14B model is about 9 GB on disk and needs at least that much free memory plus its 8192-token context. The bundled Compose `ollama` service cannot hold it in a small Docker VM (7.65 GB on the development machine), so run Ollama on the host. The `ollama-pull` service pulls `OLLAMA_MODEL` into the *Compose* service; with a host Ollama, install the model on the host yourself and do not rely on that step. On Linux, `host.docker.internal` needs an `extra_hosts: ["host.docker.internal:host-gateway"]` entry and Ollama listening on an address the container can reach; neither is configured or tested here.

**Speed.** Measured only on an Apple M3 Pro (36 GB) with host Ollama; about 15 generated tokens per second. The first request after a cold start adds model load and prompt evaluation (about 15 s more); `keep_alive` is 30 minutes. Other hardware is not measured.

**Switch.** Set the three variables, then recreate the API service (`docker compose up -d api`). **Rollback:** set `CHAT_MODE=router` and recreate `api` again; no data or schema is involved. The router chat also works with the 14B model, so the model need not be changed back.

**Check after switching** (none of this was run against a deployed stack in Phase 1): sign in, ask a data question and confirm the reply carries a source ref; ask a general question and confirm the widget marks it as not from your data; stop Ollama and confirm the standard answer with its "model unavailable" note.

## Verification status

See `docs/plans/specs/universal-connector/phase8-core-integration-status.md` for what was run, with results, and what remains unproven
(BACnet devices, MQTT brokers, live EBO).

## Operator surface for Core (guided BMS connection tests)

Core calls `POST /v1/connection-tests` on the runtime's EXISTING operator surface (same bearer token, audit log and wrong-token limiter; there is no second API). By default the surface is loopback-only inside its container, so Core (another container) cannot reach it. To enable it, with TLS and certificate verification always on:

**Architecture.** Core and the runtime share a private compose network `operator` (`internal: true`: no route outside, nothing published to the host). The runtime listens on `0.0.0.0:18113` inside the container with TLS; Core connects to `https://connector-runtime:18113` (Docker DNS), verifies the certificate chain and the host name against a CA file, and sends the bearer token. The runtime refuses to start on a non-loopback bind without TLS, or when the certificate/key cannot be loaded (fail closed). The development-only `ANZMA_OPERATOR_INSECURE_HTTP` is not wired in compose. Residual exposure: the runtime also stays on the default network (it needs it for Core ingestion and the building systems), so other containers there can reach port 18113, but only with a trusted TLS session AND the token (5 wrong tokens in 60 s lock the caller out for 60 s).

**Certificates** (`scripts/make_operator_tls.sh OUT_DIR`, local `openssl` only): a private CA (10 years, ECDSA P-256) and a server certificate (1 year) naming `DNS:connector-runtime` (extra names via `OPERATOR_TLS_EXTRA_SAN`). Mount only what each side needs, read-only: `OUT/runtime/` (certificate + key) into the runtime, `OUT/core/ca.pem` (public certificate) into Core. `OUT/ca/ca.key` stays offline and is never mounted. The key must be readable by uid 10001 (`sudo chown 10001 OUT/runtime/server.key; chmod 0400 ...`).

**Variables.**
| Side | Variable | Value |
|---|---|---|
| runtime | `ANZMA_RUNTIME_BIND` | `0.0.0.0` |
| runtime | `ANZMA_OPERATOR_TLS_CERT_FILE` / `_KEY_FILE` | `/etc/anzma-runtime/operator-tls/server.pem` / `server.key` |
| runtime | `ANZMA_RUNTIME_OPERATOR_TLS_HOST_DIR` | absolute host path of `OUT/runtime` |
| runtime | secret file `operator_token` | >= 32 ASCII characters (existing) |
| Core | `ANZMA_RUNTIME_OPERATOR_URL` | `https://connector-runtime:18113` |
| Core | `ANZMA_RUNTIME_OPERATOR_TOKEN` | the SAME value as the runtime's `operator_token` file |
| Core | `ANZMA_RUNTIME_OPERATOR_CA_FILE` | `/etc/anzma/operator-ca/ca.pem` |
| Core | `ANZMA_CORE_OPERATOR_CA_HOST_DIR` | absolute host path of `OUT/core` |

**Renewal.** The server certificate lasts one year and is loaded at start: run `scripts/make_operator_tls.sh OUT --server-only` (move the old `runtime/server.*` away first), then `docker compose restart connector-runtime`. Core keeps trusting it because the CA is unchanged. Replacing the CA means a new `core/ca.pem` and restarting Core. Rotate the token by writing a new `operator_token` file and the same value in Core's environment, then restart both.

**Failure behaviour (Core side).** Unreachable runtime, bad/untrusted/expired certificate, wrong host name, timeout, redirect or oversize/odd answer: `503 RUNTIME_UNAVAILABLE` with a fixed message; wrong token or limiter: `503 RUNTIME_AUTH_FAILED`; busy: `RUNTIME_BUSY`. Only the exception type is logged, never a URL, token or credential.
