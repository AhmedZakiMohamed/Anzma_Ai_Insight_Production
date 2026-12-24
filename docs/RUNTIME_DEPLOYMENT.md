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
| `ANZMA_CORE_URL` | `http://api:8000` in compose | Core base URL, `scheme://host[:port]`. HTTPS is required except loopback and the hosts below. |
| `ANZMA_CORE_ALLOW_HTTP_HOSTS` | `api` in compose | comma-separated internal host names that may use plain HTTP (the compose service name). Across hosts use an `https://` URL instead. |
| `ANZMA_RUNTIME_CONFIG_DIR` / `_STATE_DIR` | mounted volumes | instance files (read-only) / durable state (writable, **must persist**) |
| `ANZMA_SECRETS_MODE`, `ANZMA_SECRETS_DIR` | `files`, `/run/anzma-secrets` | one file per secret reference; `env` mode is for development only |
| `ANZMA_OPERATOR_TOKEN_REF` | `operator_token` | secret reference of the operator-surface bearer token (ASCII, at least 32 characters) |
| `ANZMA_RUNTIME_PORT` / `_BIND` | `18113` / `127.0.0.1` | operator surface. In compose it binds the container's own loopback: **do not publish it**. |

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
(`ASSET_UNRESOLVED`), the run fails with `CORE_REJECTED` and the instance opens its circuit: it never reports success. Telemetry additionally needs the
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

`source_code` and `building_code` in `settings` must match the provisioned source. Adapter settings are in each adapter's registration module
(`connectors/<adapter>/registration.py`).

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
* A batch is accepted only if Core reports **zero rejected records**; otherwise the run fails (`CORE_REJECTED`).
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
  * **Core rejects a batch** (4xx such as 422 or 413, or a reply with rejected records): the batch moves to `rejected/` (newest 50 kept; the reason category is in the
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
  duplicates; the 11 fixture events persisted once; a replay of a batch through the real API; an unmapped source rejected by Core; an unknown key
  refused with 401; circuits restored after a runtime restart; no secret in any log.
  It generates every secret per run, publishes only one random `127.0.0.1` port and never touches another Compose project or database.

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
