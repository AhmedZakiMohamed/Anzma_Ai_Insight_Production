# INGESTION_CONTRACT.md — Anzma AI Insight Core

**Contract version:** `1.0`
**Status:** v1 ingestion decisions approved and implemented in the Core. Existing write path `POST /events` (one event, internal `asset_id`, no provenance) remains supported for compatibility.
**Audience:** connector developers (any vendor, any language) and Core developers.
**Companion documents:** [`CONNECTOR_ARCHITECTURE.md`](CONNECTOR_ARCHITECTURE.md) (who does what), [`CONTRACT_TO_DB_MAPPING.md`](CONTRACT_TO_DB_MAPPING.md) (how it lands in PostgreSQL), [`CANONICAL_DATA_MODEL.md`](CANONICAL_DATA_MODEL.md) (entity semantics), [`HISTORIAN_DESIGN.md`](HISTORIAN_DESIGN.md) (storage, retention, buffering).

**How to read this document.** Entity semantics (assets, metrics, quality meanings, freshness maths, state model) are defined once in `CANONICAL_DATA_MODEL.md` and are referenced, not repeated. This document owns the **wire format**: envelope, record schemas, validation order, rejection codes, response shapes, authentication. Where an approved decision changes the canonical model, it is listed in §14 so the canonical document can be amended.

Tags: **[Decided]** approved by the team; **[Proposed]** reserved for future work and not part of v1.

---

## 1. Principles

1. **Connectors convert, the Core validates.** Vendor names, units and time zones are normalised by the connector. The Core never contains vendor-specific code and never branches on manufacturer.
2. **One door.** Every external source writes through the same ingestion interface. Seed scripts and simulators will eventually use it too.
3. **Evidence is never invented.** The Core stores what was sent, stamps its own receive time, and records what it refused and why. It does not infer `OFFLINE` from silence, and it does not repair bad data silently.
4. **Idempotent by construction.** A connector may resend any batch any number of times with the same identifiers and the Core state does not change.
5. **Core internal IDs never cross the wire.** Connectors use `asset_code` or the vendor's own `external_id`, never `asset_id`.

---

## 2. Transport and conventions

| Item | Rule |
|---|---|
| Protocol | HTTPS, JSON (`Content-Type: application/json; charset=utf-8`). TLS is mandatory outside local development. |
| Base path | `/api/v1/ingest`; approved versioned Core route. |
| Authentication | `Authorization: Bearer <api_key>` (see §11). Authentication is transport-level and **not** part of the payload, so the method can change later without a new contract version. |
| Field names | `snake_case`. |
| Codes | `metric_code` and `event_type` are lowercase `snake_case` and equal `metric_types.name` / `event_types.name`. `asset_code`, `building_code`, `source_code` match `^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$`. |
| Enumerations | `UPPERCASE` in the contract (`GOOD`, `CRITICAL`, …). The Core maps them to its stored form (existing tables store severity in lowercase). |
| Numbers | JSON numbers, finite. No strings, no `NaN`/`Infinity`. |
| Strings | UTF-8. `external_id` ≤ 128 chars. `message` ≤ 500 chars. |
| Opaque objects | `details` and `source_metadata` ≤ 8 KiB serialized each. |
| Unknown fields | Ignored; the response lists them in `warnings`. Unknown **enum values** and unknown `record_type` are rejected. |
| Body size | ≤ 5 MiB; batches also have a 5000-record maximum. |

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/v1/ingest/batches` | Submit a batch of telemetry / event / state records. A single record is a batch of one. |
| `GET` | `/api/v1/ingest/batches/{batch_id}` | Retrieve the stored result of a batch previously sent by the authenticated source (full rejection list). |
| `POST` | `/api/v1/ingest/inventory-snapshots` | Store one `inventory/1.1`, `1.2` or `1.3` snapshot (scope `ingest:inventory`). See §11.2. |
| `GET` | `/api/v1/ingest/inventory-snapshots/state` | Newest and authoritative snapshot per evidence origin for the authenticated source. See §11.2. |
| `POST` | `/api/v1/ingest/manifests` | Register one `connector-manifest/1.0` (scope `ingest:manifest`). See §11.2. |

One endpoint carries all three record types (`record_type` discriminates) so there is one validation pipeline and one idempotency mechanism. Per-type convenience endpoints are not in v1. Permission to send a type is enforced per record through key scopes (§11).

---

## 3. Time semantics

| Name | Meaning | Who sets it | Where it lives |
|---|---|---|---|
| `observed_at` | When the measurement was taken, **or when the event/state change occurred**, at the source. | Connector | `telemetry_records.ts`, `event_records.ts` |
| `received_at` | When the Core accepted the record. Core clock. **Never accepted from the sender.** | Core | new column |
| `sent_at` | When the connector sent the batch (envelope). Diagnostic only. Used to estimate clock skew; never stored as a fact time. | Connector | `ingestion_batches` |
| `evaluated_at` | When the Core computed a derived value such as freshness or state. | Core | state tables (later) |

**On `event_time`.** There is no separate `event_time` field in v1. For event records, `observed_at` **is** the event time (the moment the event happened at the source). If a vendor also provides a separate "logged at" time, the connector may put it in `source_metadata`.

### Rules

| Topic | Rule |
|---|---|
| Format | RFC 3339 in **UTC with a trailing `Z`**, fractional seconds allowed (≤ 6 digits). Example `2026-11-15T09:15:00Z`. |
| Time zones | Connectors convert to UTC before sending. A timestamp with any offset (`+02:00`) or without `Z` is **rejected** (`INVALID_TIMESTAMP`), not silently converted. The original local time may be kept in `source_metadata.original_time`. Display time zones are a Core/UI concern (building time zone). |
| Future data | `observed_at` must be ≤ `received_at + 5 min` (same tolerance `POST /events` uses today). Otherwise `FUTURE_TIMESTAMP`. |
| Too old | A record older than the maximum back-date is rejected `TIMESTAMP_TOO_OLD`: **90 days by default** (`batches.py`, `_observed_at`), overridable per source with `data_sources.max_backdate_days`. Records inside the limit are accepted, subject to natural-key conflict rules. (Owner decision 2026-12-16: the 90-day default stays. Earlier text saying "no age cutoff" was wrong and is corrected.) |
| Late-arriving data | Accepted within the configured maximum back-date; records older than the limit are rejected `TIMESTAMP_TOO_OLD` (default 90 days, nullable per-source override). A record is *late* when `received_at − observed_at` exceeds the separate source delay threshold (default 15 min **[Proposed]**). Lateness is derived, not stored. Late data never rewrites existing samples. |

An operator can configure/reset the source override with `python scripts/ingestion_admin.py set-backdate-limit --source-code SOURCE --max-backdate-days N` or `--use-default` (90 days).
| Ordering | Records may arrive in any order. The Core orders by `observed_at`. |
| Precision | Retries must reproduce `observed_at` **exactly**, including fractional seconds, or the retry is a different record. |

---

## 4. Batch envelope

Every request is one envelope. Envelope problems reject the **whole** batch; record problems reject only that record (§8).

JSON Schema (draft 2020-12):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://anzma.example/schemas/ingestion-batch-1.0.json",
  "title": "Anzma ingestion batch, contract 1.0",
  "type": "object",
  "required": [
    "contract_version",
    "batch_id",
    "sent_at",
    "source",
    "building_code",
    "records"
  ],
  "properties": {
    "contract_version": {
      "type": "string",
      "pattern": "^[0-9]+\\.[0-9]+$"
    },
    "batch_id": {
      "type": "string",
      "pattern": "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    },
    "sent_at": {
      "type": "string",
      "description": "Sender clock, UTC Z. Informational (clock-skew diagnostics); never used as observed_at."
    },
    "delivery_mode": {
      "enum": [
        "LIVE",
        "BACKFILL"
      ],
      "default": "LIVE"
    },
    "source": {
      "type": "object",
      "required": [
        "source_code",
        "connector"
      ],
      "properties": {
        "source_code": {
          "type": "string",
          "pattern": "^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}$"
        },
        "connector": {
          "type": "object",
          "required": [
            "name",
            "version"
          ],
          "properties": {
            "name": {
              "type": "string",
              "maxLength": 64
            },
            "version": {
              "type": "string",
              "maxLength": 32
            }
          }
        },
        "connector_status": {
          "type": "object",
          "description": "Optional diagnostics.",
          "properties": {
            "vendor_link": {
              "enum": [
                "CONNECTED",
                "DISCONNECTED",
                "UNKNOWN"
              ]
            },
            "buffered_records": {
              "type": "integer",
              "minimum": 0
            },
            "dropped_records": {
              "type": "integer",
              "minimum": 0
            },
            "last_poll_at": {
              "type": "string"
            }
          }
        }
      }
    },
    "building_code": {
      "type": "string",
      "pattern": "^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}$"
    },
    "records": {
      "type": "array",
      "minItems": 0,
      "maxItems": 5000,
      "items": {
        "oneOf": [
          {
            "type": "object",
            "required": [
              "record_type",
              "asset",
              "metric_code",
              "value",
              "unit",
              "observed_at"
            ],
            "properties": {
              "record_type": {
                "const": "telemetry"
              },
              "asset": {
                "type": "object",
                "description": "Exactly one of asset_code (Anzma code) or external_id (vendor ID resolved through the sending source).",
                "properties": {
                  "asset_code": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}$"
                  },
                  "external_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  }
                },
                "oneOf": [
                  {
                    "required": [
                      "asset_code"
                    ]
                  },
                  {
                    "required": [
                      "external_id"
                    ]
                  }
                ]
              },
              "metric_code": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]{0,62}$"
              },
              "value": {
                "type": "number"
              },
              "unit": {
                "type": "string",
                "minLength": 1,
                "maxLength": 16
              },
              "observed_at": {
                "type": "string",
                "description": "RFC 3339 UTC, must end with Z (checked by rule INVALID_TIMESTAMP)."
              },
              "quality": {
                "enum": [
                  "GOOD",
                  "UNCERTAIN",
                  "BAD"
                ],
                "default": "GOOD"
              },
              "source_metadata": {
                "type": "object",
                "description": "Opaque JSON, max 8 KiB serialized."
              }
            }
          },
          {
            "type": "object",
            "required": [
              "record_type",
              "source_event_id",
              "asset",
              "event_type",
              "observed_at"
            ],
            "properties": {
              "record_type": {
                "const": "event"
              },
              "source_event_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": 128
              },
              "asset": {
                "type": "object",
                "description": "Exactly one of asset_code (Anzma code) or external_id (vendor ID resolved through the sending source).",
                "properties": {
                  "asset_code": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}$"
                  },
                  "external_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  }
                },
                "oneOf": [
                  {
                    "required": [
                      "asset_code"
                    ]
                  },
                  {
                    "required": [
                      "external_id"
                    ]
                  }
                ]
              },
              "event_type": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]{0,62}$"
              },
              "observed_at": {
                "type": "string",
                "description": "Time the event occurred at the source (the 'event time')."
              },
              "severity": {
                "enum": [
                  "INFO",
                  "WARNING",
                  "CRITICAL"
                ],
                "default": "INFO"
              },
              "details": {
                "type": "object",
                "description": "Domain details; existing consumers read keys such as reason, badge, port."
              },
              "source_metadata": {
                "type": "object",
                "description": "Opaque JSON, max 8 KiB serialized."
              }
            }
          },
          {
            "type": "object",
            "required": [
              "record_type",
              "asset",
              "observed_at"
            ],
            "anyOf": [
              {
                "required": [
                  "reported_state"
                ]
              },
              {
                "required": [
                  "availability"
                ]
              }
            ],
            "properties": {
              "record_type": {
                "const": "state"
              },
              "asset": {
                "type": "object",
                "description": "Exactly one of asset_code (Anzma code) or external_id (vendor ID resolved through the sending source).",
                "properties": {
                  "asset_code": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}$"
                  },
                  "external_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128
                  }
                },
                "oneOf": [
                  {
                    "required": [
                      "asset_code"
                    ]
                  },
                  {
                    "required": [
                      "external_id"
                    ]
                  }
                ]
              },
              "observed_at": {
                "type": "string"
              },
              "reported_state": {
                "enum": [
                  "RUNNING",
                  "STOPPED",
                  "STANDBY",
                  "FAULT",
                  "UNKNOWN"
                ]
              },
              "availability": {
                "enum": [
                  "AVAILABLE",
                  "UNAVAILABLE",
                  "UNKNOWN"
                ]
              },
              "reason_code": {
                "type": "string",
                "pattern": "^[A-Z][A-Z0-9_]{0,63}$"
              },
              "message": {
                "type": "string",
                "maxLength": 500
              },
              "source_metadata": {
                "type": "object",
                "description": "Opaque JSON, max 8 KiB serialized."
              }
            }
          }
        ]
      }
    }
  }
}
```

| Field | Required | Notes |
|---|---|---|
| `contract_version` | yes | `MAJOR.MINOR` in format. **What the code does today:** Core accepts exactly `"1.0"`; any other value (even `1.1`) is rejected `422 UNSUPPORTED_CONTRACT_VERSION` (`batches.py`, `process_batch`). Accepting later 1.x minors, and a deprecation window for older MAJORs, are **[Open]** and not implemented. |
| `batch_id` | yes | UUID chosen by the connector. Idempotency key together with the authenticated source. |
| `sent_at` | yes | Sender clock, UTC `Z`. |
| `delivery_mode` | no | `LIVE` (default) or `BACKFILL` (store-and-forward replay after an outage). Informational: it never makes an asset look fresh (§9). |
| `source.source_code` | yes | Must equal the source bound to the API key, else `403 SOURCE_MISMATCH`. |
| `source.connector` | yes | Name and version, for diagnostics and audit. |
| `source.connector_status` | no | Optional JSON object (≤8 KiB) with diagnostics such as `vendor_link`, `buffered_records`, `dropped_records`, and `last_poll_at`; persisted on `ingestion_batches`. |
| `building_code` | yes | One batch serves one building. A connector serving two buildings registers two sources (per `CANONICAL_DATA_MODEL.md` §12). |
| `records` | yes | `0..5000` items. An empty array is a **keepalive**: it updates source liveness and nothing else. |

> **Implementation note.** The schema above nests all three record schemas under `records.items` for readability. The Core validates the envelope with `records` as opaque objects, then validates **each record on its own** by `record_type`, so one bad record produces one rejection instead of failing the batch.

---

## 5. Record types

### 5.1 Telemetry

Sensor readings: temperature, pressure, humidity, power, packet loss, and so on.

| Field | Req. | Type | Rule |
|---|---|---|---|
| `record_type` | yes | `"telemetry"` | |
| `asset` | yes | object | Exactly one of `asset_code` or `external_id`. |
| `metric_code` | yes | string | Must exist in `metric_types` and be allowed for the asset's system (`metric_type_system_compat`). |
| `value` | yes | number | Finite. |
| `unit` | yes | string | Must **equal** the metric's canonical unit (`metric_types.unit`). v1 has no Core-side unit conversion: the connector converts, a wrong unit is `UNIT_MISMATCH`. |
| `observed_at` | yes | string | §3. |
| `quality` | no | enum | `GOOD` (default), `UNCERTAIN`, `BAD`. See §7. |
| `source_metadata` | no | object | Raw value/unit/reference for audit. |

Natural key: `(asset, metric_code, observed_at)`.

### 5.2 Event

Discrete happenings: door forced, camera offline, link down, alarm, heartbeat.

| Field | Req. | Type | Rule |
|---|---|---|---|
| `record_type` | yes | `"event"` | |
| `source_event_id` | yes | string | The vendor's own event ID, or a deterministic value the connector derives (for example a hash of source, asset, type and `observed_at`). **[Implemented: required]** It is what keeps two distinct events in the same second from collapsing into one. |
| `asset` | yes | object | As above. |
| `event_type` | yes | string | Must exist in `event_types` and be allowed for the asset's system (`event_type_system_compat`). A `door_forced` event for a camera is rejected. |
| `observed_at` | yes | string | Event time, §3. |
| `severity` | no | enum | `INFO` (default), `WARNING`, `CRITICAL`. Reported severity; the Core does not rewrite it. |
| `details` | no | object | Domain details. |
| `source_metadata` | no | object | |

Natural key: `(source, source_event_id)`.
Heartbeats are ordinary events of type `heartbeat` (valid for every system today).

### 5.3 Equipment state

What the vendor system **itself knows** about the equipment right now.

| Field | Req. | Type | Rule |
|---|---|---|---|
| `record_type` | yes | `"state"` | |
| `asset` | yes | object | |
| `observed_at` | yes | string | When the state was true at the source. |
| `reported_state` | one of | enum | `RUNNING`, `STOPPED`, `STANDBY`, `FAULT`, `UNKNOWN`. The vendor's run state. |
| `availability` | one of | enum | `AVAILABLE`, `UNAVAILABLE`, `UNKNOWN`. Explicit evidence only. |
| `reason_code` | no | string | `UPPER_SNAKE`, vendor-neutral where possible (`VIDEO_SIGNAL_LOST`). |
| `message` | no | string | ≤ 500 chars. |
| `source_metadata` | no | object | Raw vendor state. |

At least one of `reported_state` / `availability` is required. Natural key: `(source, asset, observed_at)`.

**What a connector must not send** **[Decided, D2]**: `communication_status`, `freshness`, and `operational_state`. These describe the data path and the Core's health assessment, and are computed by the Core (`CANONICAL_DATA_MODEL.md` §8–9). A connector reports only what it knows. A state report never overrides Core-derived health; it is evidence the Core's evaluator may use. **Silence alone never produces `OFFLINE`/`UNAVAILABLE`.**

---

## 6. Identity and mapping

Full rules in `CONNECTOR_ARCHITECTURE.md` §7. Contract-level rules:

| Id | Scope | Meaning |
|---|---|---|
| `source_code` | batch | Registered data source (`data_sources`). Bound to the API key. |
| `building_code` | batch | Registered building. Must match the source's building. |
| `asset.external_id` | record | Vendor's device/point identifier, unique **within the source**. |
| `asset.asset_code` | record | Anzma's stable asset code. |
| `asset_id` | — | Core-internal. **Never** appears in the contract. |

Resolution: `(source, external_id)` → asset through `asset_external_ids`. An `asset_code` is accepted only for assets in the source's own building.

**Unmapped devices.** A record whose `external_id` has no mapping is **rejected** with `ASSET_UNRESOLVED`. A record never creates an asset. (Core can create assets from a source's discovered inventory, `sync_assets`, migration 034: Discovery calls it after a run or a placement, only on an install with `ANZMA_DISCOVERY_CREATE_ASSETS=1`; default off. See `docs/RUNTIME_DEPLOYMENT.md` section 4.) The rejected payload plus `source_id` and `external_id` are kept in `ingestion_rejections`; `v_unmapped_external_assets` reports source, external ID, count, first seen, and last seen. After mapping, the connector (or a replay tool) resends the records in a **new** batch. The bundled connectors treat a committed batch whose rejections are **all** `ASSET_UNRESOLVED` as delivered and move on (also when it answers `422`); they do not resend those records.

**Replay (charts stage 4, migration 035).** On an install with `ANZMA_DISCOVERY_CREATE_ASSETS=1`, after a discovery run or a placement Core replays, for every discovered source of the building, the records refused as `ASSET_UNRESOLVED` whose `external_id` is now linked (by discovery or by hand) to an asset in the source's building. They pass the normal checks in a new batch of the same source (`connector_name` `anzma.core-replay`, `delivery_mode` `BACKFILL`), with the back-date and future limits and the fact's `received_at` taken from the **first** receipt. A record that fails now is kept in `ingestion_rejections` with its new reason. Each refused record is replayed once (`ingestion_rejection_replays`); the original rows are not changed. At most 5000 distinct records per source per call. After a discovery run Core calls again until nothing is left; after a placement it makes one call per source, and the rest follow at the next discovery run. A source with a test-data discovery run is replayed only when `ANZMA_DISCOVERY_ACCEPT_TEST_DATA=1` and no live discovery run or link exists. The connector name `anzma.core-replay` is reserved: a batch using it is refused (`422 SCHEMA_INVALID`). Record kinds that no working key of the source may ingest wait. The source's last received / success / error values are not changed. Records refused with `asset_code` instead of `external_id` are not replayed. `ASSET_NOT_PERMITTED` is returned when a known asset resolves outside the authenticated source's building.

---

## 7. Data quality

Exactly three values **[Decided, D1]**.

| Value | Meaning | Effect |
|---|---|---|
| `GOOD` | Valid and trusted. Default. | Used by KPIs, alerts, charts. |
| `UNCERTAIN` | Valid, but the source flags low confidence (sensor warming up, substituted value). | Included by default; evidence is marked as uncertain. |
| `BAD` | Structurally valid but unusable (source-declared bad, or outside the metric's plausible range as judged by the Core). | Stored for audit; **excluded** from KPIs and alerts. |

**Missing data is not a quality value.** `MISSING` is not accepted. A value that was not obtained is the *absence* of a record, detected by the Core from freshness and gap analysis (§9). A connector that knows a value is unavailable simply sends no record for it, and reports a degraded link through `connector_status` if relevant. `metric_types.min_plausible` and `max_plausible` are optional bounds; an otherwise valid value outside a configured bound is stored with `quality=BAD` and an `OUT_OF_PLAUSIBLE_RANGE` warning, and the valid telemetry view excludes it from operational readers.

Invalid data (bad schema, unknown asset/metric, wrong unit, non-finite value) is **rejected**, never stored as `BAD`.

---

## 8. Batch processing

### 8.1 Limits

| Limit | Default | |
|---|---|---|
| Records per batch | `0..5000` | `0` = keepalive. More → `413 BATCH_TOO_LARGE`. |
| Body size | 5 MiB | |
| `details` / `source_metadata` | 8 KiB each | Larger → record rejected `PAYLOAD_TOO_LARGE`. |

v1 enforces a 5 MiB request limit and 5000 records per batch. Connectors should target ≈ 500–1000 records per batch.

### 8.2 Acceptance model — partial acceptance **[Approved for v1, 18 November 2026]**

| Problem found | Result |
|---|---|
| **Envelope-level** (malformed JSON, bad `batch_id`, unknown source/building, `source_code` ≠ authenticated source, unsupported version, too large) | The **whole batch is refused**. HTTP 4xx. Nothing is stored. |
| **Record-level** (any rule in §10) | **Only that record** is rejected, with a reason code. Valid records in the same batch are stored. |

Example: 1000 records, 990 valid, 10 invalid → `accepted: 990`, `rejected: 10`, each rejection has an index and a reason.

Per-record outcomes: `accepted`, `duplicate` (idempotent no-op), `rejected`.

**Atomicity and response meaning.** One database transaction per batch covers accepted fact rows, the `ingestion_batches` row, and `ingestion_rejections`. A transaction/database failure rolls everything back and returns retryable `503`; the client retries the same body and `batch_id`. Record validation failures do not abort the transaction: valid rows and rejected-record audit rows commit together. The response includes `transaction: COMMITTED`; `200 PARTIAL` means mixed outcomes committed. `422 REJECTED` means every record was rejected and that rejection audit committed; clients must not treat it as proof that no server-side operation occurred. Envelope-level errors occur before a batch audit is created.

### 8.3 Batch idempotency

* Key: `(source, batch_id)`.
* Replay with the **same** payload → the stored result is returned unchanged, header `Idempotent-Replay: true`, no side effects.
* Same `batch_id` with a **different** payload (the Core stores a SHA-256 of the body) → `409 BATCH_ID_REUSED`.
* Records rejected in a batch are **not** retried by resending the same `batch_id`. Fix them and send a **new** `batch_id`.

### 8.4 Duplicates and conflicts **[Approved for v1, 18 November 2026]**

| Case | Outcome |
|---|---|
| Same natural key, same content | `duplicate`. Counted, not stored again. |
| Same natural key, different content | **First write wins.** The existing row is untouched; the new record is rejected `CONFLICT` and kept in `ingestion_rejections`. This v1 has no correction/overwrite operation. |

"Same value" for telemetry means `|a − b| ≤ 1e-9 × max(1, |a|)` after the connector's own conversion, so a retried `24.6` versus `24.600000000000001` is a duplicate, not a conflict. For events, `(source, source_event_id)` is the identity and same content compares event type, severity, details, and `observed_at`; reuse with any difference is a conflict. Two different `source_event_id` values may represent distinct events for the same asset/type/instant. Legacy events without source IDs retain the natural key `(asset_id, event_type_id, ts)` and the legacy endpoint still returns 409 for a duplicate. For states, same content compares reported state, availability, reason, and message.

There is **no correction mechanism in v1.** A sender that legitimately needs to correct an earlier value has no supported path yet. **[Open]** `supersedes` semantics for sanctioned corrections, a v1.x candidate.

---

## 9. Freshness

Full formulas live in `CANONICAL_DATA_MODEL.md` §9. This section fixes the contract-visible behaviour.

**Who computes it:** the Core only **[Decided, D2]**. Connectors never send a freshness or communication status.

**Inputs the Core keeps per record:** `last_observed_at` (data age) and `last_received_at` (source liveness).

| Concept | Rule |
|---|---|
| Expected reporting interval `E` | Per `(asset, metric)`; resolved in this order: asset+metric override → asset-type+metric default → source default → global default (telemetry 900 s, heartbeat 3600 s, taken from observed seed behaviour). |
| Stale threshold | `FRESH` if `age ≤ 2E`; `STALE` if `2E < age ≤ 5E`; `MISSING` if `age > 5E`. Factors configurable. |
| `UNKNOWN` | No observation has ever been received for the series. Never shown as `FRESH`. |
| Event-only devices | Door readers and similar have no telemetry expectation: `NOT_APPLICABLE` unless they send heartbeats. |
| Different per device/metric? | **Yes.** `E` is per `(asset, metric)`. A 15-minute temperature series and an hourly heartbeat on the same asset are judged independently. |
| Source-level liveness | E4b states are `ALIVE`, `SILENT`, `UNKNOWN`, and `DISABLED`. Disabled source status takes precedence and yields `DISABLED`. Otherwise, `UNKNOWN` means no batch was received or no usable keepalive expectation exists. Evidence is `data_sources.last_received_at` from any received batch, including an all-rejected batch. `SILENT` applies only when elapsed time is **greater than 3×** the expected keepalive interval; it is `ALIVE` at or below that boundary. The interval is 300 s by default, with a nullable per-source override. `ANZMA_SOURCE_SILENCE_MULTIPLIER` configures the 3× multiplier. |
| Backfill | Freshness uses `observed_at`. A `BACKFILL` batch of old readings does **not** make an asset fresh. |

Worked example (`E = 900 s`): last reading 20 min ago → `FRESH`; 50 min → `STALE`; 90 min → `MISSING`.

Source liveness is evidence only. `last_success_at`, `last_error_at`, `last_error`, and the latest `connector_status` are exposed as separate diagnostic evidence and do not change the liveness state. For each evaluation, a source is **mass-stale** only when at least 3 active expected series exist and at least 50% are `STALE` or `MISSING`; configure these defaults with `ANZMA_MASS_STALE_MIN_SERIES` and `ANZMA_MASS_STALE_PERCENT`. Open-gap cause classification is: `SOURCE_SUSPECTED` for a `SILENT` source or an `ALIVE` mass-stale source; `NO_DATA` for an `ALIVE` source that is not mass-stale; otherwise leave cause `UNKNOWN`. Classification changes are audited and apply only to open gaps. Source liveness and gap causes never change asset health, create `OFFLINE`/`UNAVAILABLE`, or generate alerts.

---

## 10. Validation order and rejection codes

Each record is validated in this order; the first failure rejects it.

1. `record_type` known → `UNKNOWN_RECORD_TYPE`
2. Structure: required fields, types, enums → `SCHEMA_INVALID`
3. Record type permitted for the key's scopes → `SCOPE_DENIED`
4. Asset resolves (`ASSET_UNRESOLVED`) and is permitted for the source (`ASSET_NOT_PERMITTED`)
5. Metric / event type known → `UNKNOWN_METRIC` / `UNKNOWN_EVENT_TYPE`
6. Compatible with the asset's system → `METRIC_NOT_COMPATIBLE` / `EVENT_NOT_COMPATIBLE`
7. Unit equals canonical unit → `UNIT_MISMATCH`
8. Timestamp format → `INVALID_TIMESTAMP`; not future → `FUTURE_TIMESTAMP`; not too old → `TIMESTAMP_TOO_OLD` (default maximum back-date 90 days; nullable `data_sources.max_backdate_days` overrides per source)
9. Value finite → `INVALID_VALUE`
10. Size limits → `PAYLOAD_TOO_LARGE`
11. Plausible range: outside `min_plausible`/`max_plausible` ⇒ **stored as `BAD`** with a warning, not rejected
12. Natural key: same content ⇒ `duplicate`; different content ⇒ `CONFLICT`

### 10.1 Record-level reason codes (in `rejected[]`)

| Code | Meaning |
|---|---|
| `UNKNOWN_RECORD_TYPE` | `record_type` is not `telemetry`, `event` or `state`. |
| `SCHEMA_INVALID` | Missing/wrong-typed field or invalid enum. `message` names the field path. |
| `SCOPE_DENIED` | The key lacks the scope for this record type. This spelling is canonical; code does not emit `SCOPE_FORBIDDEN`. |
| `ASSET_UNRESOLVED` | `external_id` has no mapping for this source, or `asset_code` unknown. |
| `ASSET_NOT_PERMITTED` | Asset belongs to another building than the source. |
| `UNKNOWN_METRIC` / `UNKNOWN_EVENT_TYPE` | Code not registered. |
| `METRIC_NOT_COMPATIBLE` / `EVENT_NOT_COMPATIBLE` | Valid code, wrong system for this asset. |
| `UNIT_MISMATCH` | Unit differs from the metric's canonical unit. |
| `INVALID_TIMESTAMP` | Not RFC 3339 UTC with `Z`. |
| `FUTURE_TIMESTAMP` | More than 5 min ahead of `received_at`. |
| `TIMESTAMP_TOO_OLD` | Older than the configured maximum back-date. |
| `INVALID_VALUE` | Not a finite number. |
| `PAYLOAD_TOO_LARGE` | `details` or `source_metadata` over 8 KiB. |
| `CONFLICT` | First write wins: same key, different content. |

### 10.2 Batch-level errors (HTTP)

| HTTP | Code | Retry with same `batch_id`? |
|---|---|---|
| 400 | `INVALID_CONTENT_LENGTH` | No — fix the request |
| 401 | `AUTH_MISSING` / `AUTH_INVALID` | No — supply a key / fix credentials |
| 403 | `SOURCE_MISMATCH`, `SOURCE_DISABLED` | No |
| 409 | `BATCH_ID_REUSED` | No — use a new `batch_id` |
| 413 | `BATCH_TOO_LARGE` | No — split the batch |
| 429 | `RATE_LIMITED` | Yes — honour `Retry-After` |
| 422 | `UNSUPPORTED_CONTRACT_VERSION`, `UNKNOWN_BUILDING`, all records rejected | No — envelope errors need correction; rejected records are audited |
| 503 | `INGESTION_SCHEMA_NOT_APPLIED`, `SERVICE_UNAVAILABLE` | Retry same batch after migration or transient database recovery |

**Request-model validation on `/api/v1/ingest/*`:** an absent Authorization header returns `401 AUTH_MISSING`; a present header with a malformed key shape returns `401 AUTH_INVALID`; a key-shaped header returns `422 SCHEMA_INVALID` with the first field path and no submitted values. Other routes retain FastAPI's default validation response.

Ingestion POSTs use a per-source-credential token bucket, applied only after successful authentication. `ANZMA_INGEST_RATE_LIMIT_PER_MIN` sets the refill rate (default 60 tokens per minute); `ANZMA_INGEST_RATE_LIMIT_BURST` sets bucket capacity (default 10 tokens). The current limiter is in-memory and per API process; multi-process deployments have independent buckets until a shared store is introduced. A rejected request returns `429 RATE_LIMITED` with an integer `Retry-After` value.

---

## 11. Authentication and authorization

**Approved for v1 on 18 November 2026:** one rotatable API key per data source, with limited permissions. The key is sent in the Authorization header, stored only as a one-way hash, and bound to exactly one registered source/building. No key or secret is included in the JSON payload.

| Aspect | v1 rule |
|---|---|
| Presentation | `Authorization: Bearer azk_<prefix>_<secret>` |
| Storage | Only a SHA-256 hash of the high-entropy random token is stored in `source_credentials`, plus a short prefix for lookup. The full secret is shown once at provisioning. |
| Binding | A key belongs to exactly one source, and therefore one building. A request whose `source.source_code` differs from the key's source is refused `SOURCE_MISMATCH`. |
| Scopes | `ingest:telemetry`, `ingest:event`, `ingest:state` (checked per record on batches); `ingest:inventory` (inventory snapshots, migration 025); `ingest:manifest` (adapter manifest registration, migration 026). No existing key has the last two: a key must be issued with them. |
| Lifecycle | Expiry is optional; revocation is immediate; multiple active keys per source support rotation; `last_used_at` is recorded. |
| Disabled source | `status = DISABLED/ERROR` or revoked key ⇒ `403 SOURCE_DISABLED`. |
| Errors | Never reveal whether a source exists. Missing Authorization is `401 AUTH_MISSING`; a malformed, unknown, revoked, or expired key is `401 AUTH_INVALID` or `403 SOURCE_DISABLED` as applicable. |
| Development | Provision a source key with `scripts/ingestion_admin.py`; there is no unauthenticated development bypass. |

**Context.** Ingestion authentication remains separate from user access and continues to use per-source keys. User-facing REST and Socket.IO require an active user session and the existing RBAC permission/scope checks. `ANZMA_API_TOKEN` is a machine credential limited to `POST /events` and `POST /alerts/run`; it cannot read user data or create a browser session. `/health`, `/ready`, and static dashboard assets are intentionally public for health checks and page delivery. PostgreSQL and Ollama host ports bind to loopback by default. Use HTTPS and set `ANZMA_COOKIE_SECURE=true` when the API is accessed through TLS.

### 11.1 Provision a source and send the first batch

Run these from the repository root. Replace the example project name and host API port with the values used for the deployment. First inspect the fresh seed's buildings and assets, then use a building ID and asset code from those query results:

```sh
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml \
  exec -T db psql -U postgres -d anzma -c 'SELECT building_id,name FROM buildings ORDER BY building_id;'
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml \
  exec -T db psql -U postgres -d anzma -c 'SELECT asset_code,name FROM assets ORDER BY asset_id LIMIT 12;'
```

Assign an external-safe building code, create a source and one-time key, then map an external asset ID to an asset in that source's building:

```sh
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml \
  exec -T api python scripts/ingestion_admin.py register-building \
  --building-id BUILDING_ID --building-code SITE-A
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml \
  exec -T api python scripts/ingestion_admin.py create-source \
  --source-code demo-source --building-code SITE-A --connector-name demo --connector-version 1
docker compose --env-file .env -p anzma-insight -f deploy/compose/docker-compose.yml \
  exec -T api python scripts/ingestion_admin.py map-asset \
  --source-code demo-source --external-id device-001 --asset-code ASSET_CODE_FROM_QUERY
```

`create-source` prints the API key once. Copy it directly into a secret manager or a protected shell variable; do not put it in a payload, script file, terminal transcript, or source control. Set `API_URL` to the deployment's API base URL and `API_KEY` to the secret value without echoing it. The following example sends one temperature measurement for the mapped device:

```sh
API_URL=http://localhost:8000
printf 'API key: '
stty -echo
trap 'stty echo' EXIT
IFS= read -r API_KEY
stty echo
trap - EXIT
printf '\n'
OBSERVED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
BATCH_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
curl -sS -i -X POST "$API_URL/api/v1/ingest/batches" \
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
  --data-binary @- <<JSON
{
  "contract_version": "1.0",
  "batch_id": "$BATCH_ID",
  "sent_at": "$OBSERVED_AT",
  "source": {"source_code": "demo-source", "connector": {"name": "demo", "version": "1"}},
  "building_code": "SITE-A",
  "records": [{
    "record_type": "telemetry",
    "asset": {"external_id": "device-001"},
    "observed_at": "$OBSERVED_AT",
    "metric_code": "temperature",
    "value": 22.5,
    "unit": "C"
  }]
}
JSON
unset API_KEY
```

An accepted first record returns `200`, `status: ACCEPTED`, and `transaction: COMMITTED`. Retain the `batch_id` for retry and audit lookup. For a non-default host port, use that port in `API_URL`; container-to-container clients continue to use the service's internal port.

### 11.2 Companion endpoints: inventory snapshots, manifests, status (added after v1; the batch contract above is unchanged)

All three source-key endpoints use the same `Authorization: Bearer azk_...` rule, the same error envelope (`{"error": {"code", "message", "retryable"}}`), the per-key rate limit (`429` + `Retry-After`) and the 5 MiB body cap (`413`, codes `SNAPSHOT_TOO_LARGE` / `MANIFEST_TOO_LARGE`) read before the key is looked up. A key without the endpoint's scope gets `403 SCOPE_DENIED`.

**`POST /api/v1/ingest/inventory-snapshots`** (scope `ingest:inventory`, migration 025). Body: an `inventory/1.1` snapshot (`snapshot_id`, `source_code`, `connector_id`, `connector_version`, `generated_at`, `complete`, `blocking_issues`, `assets`, `points`, `evidence_origin` `lab_restored_backup` | `live_customer_site`, `scope` `local_server` | `site_wide`, `coverage.local` / `coverage.site`, `evidence_digest`, `content_hash`; the hash rule is in `connectors/sdk/inventory_v11.py` and `app/boxes/ingestion/impl/inventory.py`). Answers `201` stored, or `200` + `Idempotent-Replay: true` for the same `snapshot_id` and `content_hash`. The answer states `scope`, `evidence_origin`, `coverage`, `authority` (`observed` | `authoritative_local`) and `authority_reason`. Only a complete `local_server` snapshot newer than the current one becomes authoritative; `site_wide` is never promoted in this phase. Snapshots are immutable and never write `assets`, mappings or discovered assets. Errors: `409 SNAPSHOT_ID_REUSED`; `422` with `CONTRACT_VERSION_UNSUPPORTED`, `ORIGIN_REQUIRED`, `SOURCE_MISMATCH`, `SNAPSHOT_INVALID`, `HASH_MISMATCH` or `COVERAGE_INCONSISTENT`; `503 INVENTORY_SCHEMA_NOT_APPLIED`.

**`inventory/1.2` (additive over 1.1; same route, same envelope, migration 028).** The body is an `inventory/1.1` snapshot with `contract_version` `inventory/1.2`, and every entry of `assets` has ONE extra required field, `holds_points` (boolean). Core negotiates by `contract_version`: `inventory/1.1` is accepted and stored exactly as before (its assets have no `holds_points`; it is stored as NULL, "not stated"); any other version is `422 CONTRACT_VERSION_UNSUPPORTED`. In 1.2 `assets` is the RAW TREE: every node the vendor system listed, value-holders AND folders/containers, so a folder with no data reaches Core. Per node: `external_id` (original vendor id), `asset_type` = the VENDOR type, unmodified (the connector never maps it to building, floor, system or asset), `parent_external_id` = the nearest listed container, `location` = the path of its ancestors (names joined with ` / `, as in 1.1), and `holds_points` = the vendor reported value items directly inside this node (a fact about the listing, not a classification). Rules added to the 1.1 rules: `holds_points` must be a boolean; a point may only reference a node with `holds_points = true`; the 1.1 rules (unique ids, parents must be listed nodes, no cycles, points reference listed nodes, hash) are unchanged. `content_hash` covers `holds_points` and the 1.2 version string, so a 1.1 hash is never valid as 1.2 and the reverse. Design choice (why this and not a parallel `nodes` array): a second structure would need a second parent/id/hash/size rule set in the SDK, Core and the store and would let a node exist twice; extending the asset record needs one optional-in-storage column, keeps ids, parents, the 50,000-asset cap and the hash rules as they are, and `inventory/1.1` readers are untouched. Vendor `node_kind` is deliberately NOT added: naming a folder a building or floor is Discovery's decision (design `docs/plans/specs/discovery/discovery-box-design.md`). Folders and value-holders with zero points reach Discovery as raw nodes with `point_count` 0, which is how the `no_data` gap arises from real data. `holds_points` per connector: for EBO it means the listing of that container returned value items; for BACnet/IP it means "a device, structurally the holder of its objects" (the connector has no folder level and does not check the object list), so a BACnet device with no readable objects is `holds_points` true with zero points. A raw tree lists at most 50,000 nodes (Core's asset cap, `SNAPSHOT_TOO_LARGE`; folders count against it; the v1.2 SDK refuses more, 1.1 is unchanged). Root and completeness: the node where the walk starts has `parent_external_id` null (for EBO it may sit below the server, e.g. a configured root folder); a parent is only ever a listed node, never guessed from an id. A COMPLETE v1.2 raw tree needs the whole walk in ONE process: when a walk is resumed from a cursor in a new process, nodes whose listing parent that process did not see get a null parent and the snapshot carries the blocking issue `incomplete_reason:parent_unlisted` (a count, no ids), so it is never `complete` and Discovery never claims `no_data` from it. The route's OpenAPI description still says "inventory/1.1" (the body is a generic object, so the OpenAPI snapshot is unchanged).

**`inventory/1.3` (connector labels, additive over 1.2; migration 031; owner direction 2026-12-22).** Same route, envelope and rules as 1.2. Every entry of `assets` has six more fields, all present and inside `content_hash`: `role` (required: `building`, `floor`, `room`, `device` or `other`), `system` (the system's name in the source's own words), `category` (`HVAC`, `NETWORKING`, `ACCESS_CONTROL`, `CCTV`, `FIRE_ALARM`, only when the connector is sure), `safety` (boolean), `number` (the client's building or floor number) and `vendor` (maker). All but `role` may be null. Text is at most 128 printable characters. This REVERSES the 1.2 rule that a connector never says what a node is: in 1.3 the connector does, and Core never fills a label in. An adapter labels every node or none; the runtime sends 1.3 when it does and 1.2 when it does not. `inventory/1.1` and `1.2` are unchanged. **Used by Discovery (2026-12-23):** it copies these labels into the merged building tree and has no rules of its own (`docs/plans/specs/connector-labels/spec.md`).

**Second source of the same snapshot: Discovery through a trusted internal store (contract written 2026-12-20, step 2b.1; built in step 2b.8 with fakes only, not run against a database; needs the Ingestion owner's notice).** Core receives `inventory/1.1` and `inventory/1.2` either (a) from a connector push over the route above, or (b) from Core's Discovery box, which called the connector runtime and got the snapshot in the reply (`docs/RUNTIME_DEPLOYMENT.md` section 8). Path (b) adds no route and no wire format: the body is the 1.2 body defined here.
* **Where it lives.** A separate factory in `app/boxes/ingestion/api.py`, `trusted_inventory_store(db) -> TrustedInventoryStore`, with one method `store(source_code: str, body: dict) -> InventoryOutcome` (same outcome type as `submit_inventory_snapshot`; one shared write function in `impl/box.py` serves both). It is NOT a method of the `IngestAPI` Protocol that the routers hold. Only `app/shell/container.py` builds it and hands it to Discovery as a narrow port. A test fails if any module under `app/api/` imports it.
* **No source key, no scope check, no per-key rate limit** (the caller is trusted by construction). The source must exist and be enabled.
* **Same rules, same code:** `validate_snapshot` (so `source_code` in the body must equal the argument; hash; 50,000 assets and 200,000 points; `holds_points` and every 1.1 rule), the same promotion rule, the same insert: one validator, one write path. Idempotent replay: the same `snapshot_id` and `content_hash` returns the stored result with `replay` true; the same `snapshot_id` with another hash is `409 SNAPSHOT_ID_REUSED`.
* **Extra checks on the trusted path, done by Discovery before it calls `store`** (`app/boxes/discovery/impl/trusted.py`, `store_checked`; the Container passes the store to `discovery_box(..., inventory_store=)`) (the runtime is trusted but a wrong body must not become authoritative): `scope` is `local_server`; `evidence_origin` is `live_customer_site`; `connector_id` equals the one expected for that instance in Core's source map; `generated_at` is not later than now plus 5 minutes. A failure is Discovery's `SNAPSHOT_REJECTED` (stop-class), nothing is stored. How a simulator-backed stack, which would also say `live_customer_site`, is told apart is [open O3]. **Changed 2026-12-22 (owner):** with `ANZMA_DISCOVERY_ACCEPT_TEST_DATA=1` (test installs only, off by default) `lab_restored_backup` is also accepted and stays marked so: the discovery run records `test_data` (migration 032), every reader labels it, it is never compared with live data, and with the switch off test runs are not served.
* **Errors** (typed `IngestionError`, fixed text, no id or value): `404 SOURCE_NOT_FOUND`, `422` with the existing inventory codes, `409 SNAPSHOT_ID_REUSED`, `503 INVENTORY_SCHEMA_NOT_APPLIED` / `SERVICE_UNAVAILABLE` (the last two are retryable: Discovery retries the STORE from the copy it holds, without walking again).
* **Size:** the 5 MiB route cap (`app/api/ingestion_api.py:127`) is an HTTP-edge cap and does not apply here; Discovery's gateway enforces its own byte cap (default 32 MiB) before it parses, and the node and point caps still apply. A snapshot of 5 to 32 MiB is storable through (b) but not through (a). [open O2]
* **Version:** Ingestion box `CONTRACT_VERSION` **1.4.0 -> 1.5.0** (MINOR: one new factory and Protocol; no route, ingest 1.0, inventory/1.1, inventory/1.2 or existing signature changes; no golden or OpenAPI change). No migration.

**`GET /api/v1/ingest/inventory-snapshots/state`** (same scope). Per evidence origin: the newest snapshot (coverage, blocking issues as counts) and the authoritative local-server snapshot, for the authenticated source only. Lab and live are never merged.

**`POST /api/v1/ingest/manifests`** (scope `ingest:manifest`, migration 026). Body: one `connector-manifest/1.0` document with exactly the fields `id`, `version`, `api_contract` (`connector-manifest/1.0`), `vendor`, `supported_domains`, `capabilities`, `authentication_modes`, `pagination_style` (`cursor` | `offset` | `none`), `freshness_model`, `minimum_core_version`; every value is pattern-limited, so no free text or secret can be stored. `201` stored; `200` + `Idempotent-Replay: true` for the same `(id, version)` with the same content; `409 MANIFEST_VERSION_CONFLICT` for different content (raise the version; a registered manifest is never overwritten); `422 MANIFEST_INVALID` (the message names the field, never the value); `503 MANIFEST_SCHEMA_NOT_APPLIED`. Core never reads connector files: manifests reach it only this way or through `scripts/register_connector_manifests.py` (run at provisioning; it is the only reader of `connectors/*/manifest.json`).

**Operator read routes (not source-key; user session and RBAC).** `GET /api/v1/connectors` (status of the sources in the caller's scope), `GET /api/v1/connectors/manifests`, `GET /api/v1/connectors/{source}/status`, `GET /api/v1/connectors/{source}/mapping-review?evidence_origin=&status=all|mapped|unmapped&limit=&offset=`. Permission `sources.view`. Administrators see every building; any other user only the buildings of a building-wide scope (a scope limited to one system is refused, because one source feeds several systems). A source outside the caller's scope answers `404 SOURCE_NOT_FOUND`, exactly like an unknown source. Status shows adapter name, version and capabilities, enabled, last receive / success / error time, the **category** of the last error (the reason code only, never the text), stored liveness, and per evidence origin the newest snapshot's counts of mapped and unmapped assets and points. The mapping review lists the newest snapshot's points with the Core device each resolves to (`device` null = unmapped); a point counts as mapped when its device is mapped, because Core stores no point-to-metric mapping yet. No key, token, credential id or inventory metadata is ever returned. **The review is read-only in this slice: saving or approving a mapping is a later slice.**

---

## 12. Responses

All batch responses share one shape. `rejected[]` lists at most 100 entries; when more exist, `rejected_truncated` is `true` and the complete list (including payload and external ID when present) is available through `GET /api/v1/ingest/batches/{batch_id}`. Migration 008 persists `delivery_mode`, `connector_status`, rejection source/external identifiers, optional per-source maximum back-date, and optional metric plausibility bounds.

### 12.1 Fully accepted — `200`

```json
{
  "batch_id": "b5c1a6a0-3c5e-4e0e-9a1e-2b7d8c1f0a11",
  "status": "ACCEPTED",
  "received_at": "2026-11-15T09:15:05Z",
  "contract_version": "1.0",
  "counts": { "received": 3, "accepted": 3, "duplicate": 0, "rejected": 0 },
  "results": [
    { "index": 0, "record_type": "telemetry", "outcome": "ACCEPTED", "record_id": 123 },
    { "index": 1, "record_type": "event", "outcome": "ACCEPTED", "record_id": 456 },
    { "index": 2, "record_type": "state", "outcome": "ACCEPTED", "record_id": 789 }
  ],
  "rejected": [],
  "rejected_truncated": false,
  "warnings": [],
  "transaction": "COMMITTED"
}
```

### 12.2 Partially accepted — `200`

```json
{
  "batch_id": "6f1d9c1e-91b4-4b79-8f0e-5a3d7c2e4b10",
  "status": "PARTIAL",
  "received_at": "2026-11-15T09:30:05Z",
  "contract_version": "1.0",
  "counts": { "received": 3, "accepted": 1, "duplicate": 1, "rejected": 1 },
  "results": [
    { "index": 0, "record_type": "telemetry", "outcome": "ACCEPTED", "record_id": 123 },
    { "index": 1, "record_type": "event", "outcome": "DUPLICATE" },
    { "index": 2, "record_type": "telemetry", "outcome": "REJECTED", "reason_code": "UNIT_MISMATCH",
      "message": "unit does not match the canonical unit" }
  ],
  "rejected": [
    { "index": 2, "record_type": "telemetry", "reason_code": "UNIT_MISMATCH",
      "message": "unit does not match the canonical unit" }
  ],
  "rejected_truncated": false,
  "warnings": [ { "index": 0, "code": "UNKNOWN_FIELD", "message": "unknown field 'foo' ignored" } ],
  "transaction": "COMMITTED"
}
```

### 12.3 Nothing accepted — `422`

Same body, `"status": "REJECTED"`, `counts.accepted = 0` and at least one rejection. A batch consisting only of duplicates is **not** this case: it returns `200 ACCEPTED` with `duplicate > 0`.

### 12.4 Batch-level error — `4xx / 5xx`

```json
{
  "error": {
    "code": "SOURCE_MISMATCH",
    "message": "source_code 'vendor-b' does not match the authenticated source",
    "retryable": false
  },
  "batch_id": "b5c1a6a0-3c5e-4e0e-9a1e-2b7d8c1f0a11"
}
```

Database-unavailable `503` responses set `retryable: true`; retry the same `batch_id`. Schema-not-applied `503` requires migrations 006–008 before retrying. A replay of an already committed exact batch returns the saved response with `Idempotent-Replay: true`.

### 12.5 Connector retry rule of thumb

| Response | Connector action |
|---|---|
| `200` (`ACCEPTED` / `PARTIAL`) | Done. Keep rejected records for operator review; do not resend them unchanged. |
| `422` with `status: REJECTED` where every rejection is `ASSET_UNRESOLVED` | Done: Core has committed and kept the records. Do not stop the connector for this. |
| `422`, `400`, `401`, `403`, `409`, `413` | Do not retry blindly. Fix the cause (credentials, mapping, payload, size). |
| Database `503`, network error | Retry the **same batch with the same `batch_id`** and exponential backoff with jitter. For schema-not-applied `503`, wait until migrations 006–008 are deployed. |

---

## 13. Examples

### 13.1 One envelope with all three record types

```json
{
  "contract_version": "1.0",
  "batch_id": "b5c1a6a0-3c5e-4e0e-9a1e-2b7d8c1f0a11",
  "sent_at": "2026-11-15T09:15:04Z",
  "delivery_mode": "LIVE",
  "source": {
    "source_code": "vendor-a-bms-main-tower",
    "connector": {
      "name": "vendor-a-connector",
      "version": "0.3.1"
    },
    "connector_status": {
      "vendor_link": "CONNECTED",
      "buffered_records": 0,
      "dropped_records": 0,
      "last_poll_at": "2026-11-15T09:15:00Z"
    }
  },
  "building_code": "MAIN-TOWER",
  "records": [
    {
      "record_type": "telemetry",
      "asset": {
        "external_id": "TS-114"
      },
      "metric_code": "temperature",
      "value": 24.6,
      "unit": "C",
      "observed_at": "2026-11-15T09:15:00Z",
      "quality": "GOOD",
      "source_metadata": {
        "original_value": 76.28,
        "original_unit": "F"
      }
    },
    {
      "record_type": "event",
      "source_event_id": "evt-000184233",
      "asset": {
        "asset_code": "ACS-RDR-02"
      },
      "event_type": "door_forced",
      "observed_at": "2026-11-15T09:21:47Z",
      "severity": "CRITICAL",
      "details": {
        "note": "door forced"
      }
    },
    {
      "record_type": "state",
      "asset": {
        "asset_code": "CCTV-CAM-02"
      },
      "observed_at": "2026-11-15T09:20:11Z",
      "availability": "UNAVAILABLE",
      "reported_state": "FAULT",
      "reason_code": "VIDEO_SIGNAL_LOST",
      "message": "no video signal"
    }
  ]
}
```

### 13.2 Two vendors, one canonical form

Vendor A sends Fahrenheit and epoch seconds, Vendor B sends `"Celsius"` and a `+02:00` offset. Both connectors emit the **same** canonical record (values illustrative):

```json
{
  "record_type": "telemetry",
  "asset": {
    "external_id": "TS-114"
  },
  "metric_code": "temperature",
  "value": 24.6,
  "unit": "C",
  "observed_at": "2026-11-15T09:15:00Z",
  "quality": "GOOD",
  "source_metadata": {
    "original_value": 76.28,
    "original_unit": "F"
  }
}
```

### 13.3 Conformance vectors

A connector is not considered ready until its tests reproduce these outcomes against the Core's validation:

| # | Input | Expected |
|---|---|---|
| 1 | Valid envelope, 3 records | `200 ACCEPTED`, `accepted = 3` |
| 2 | Same envelope resent, same `batch_id` | `200`, stored result, `Idempotent-Replay: true` |
| 3 | Same `batch_id`, one value changed | `409 BATCH_ID_REUSED` |
| 4 | Same telemetry key, same value, new batch | `duplicate = 1` |
| 5 | Same telemetry key, different value, new batch | `CONFLICT`, first value kept |
| 6 | `observed_at` = `2026-11-15T11:15:00+02:00` | `INVALID_TIMESTAMP` |
| 7 | `observed_at` 10 min in the future | `FUTURE_TIMESTAMP` |
| 8 | `door_forced` for a camera | `EVENT_NOT_COMPATIBLE` |
| 9 | `temperature` with unit `F` | `UNIT_MISMATCH` |
| 10 | `external_id` not mapped | `ASSET_UNRESOLVED`, payload kept for review |
| 11 | `quality: "MISSING"` | `SCHEMA_INVALID` |
| 12 | `state` with only `communication_status` | `SCHEMA_INVALID` |
| 13 | 1000 records, 10 invalid | `PARTIAL`, `accepted = 990`, `rejected = 10` |
| 14 | 5001 records | `413 BATCH_TOO_LARGE` |
| 15 | Wrong `source_code` for the key | `403 SOURCE_MISMATCH` |
| 16 | 0 records, valid key | `200`, source liveness updated |

All 16 vectors in §13.3 have database-backed automated coverage in `tests/integration/test_frontend_api.py`; run with `python tests/integration/test_frontend_api.py`. All 16 passed against the disposable PostgreSQL database on 19 November 2026. The same run covers the additional 0.4 reason-code, authentication, back-date, delivery diagnostics, rejection audit/cap, and plausibility-range behaviors.

---

## 14. Amendments this contract makes to `CANONICAL_DATA_MODEL.md`

| Canonical text | Change | Reason |
|---|---|---|
| §13 and §16.6: `quality` includes `MISSING`; `data_gaps.cause = 'SOURCE_DECLARED_MISSING'` | Remove `MISSING` from quality; remove the `SOURCE_DECLARED_MISSING` cause | D1 |
| §16.3 state example sends `communication_status` | State records carry only `reported_state` and `availability` | D2 |
| §8 `operational_state` / `communication_status` as connector-reportable | Core-derived only | D2 |
| §16.6 `source_event_id`: "required for connectors (recommended)" | Required | Avoid collapsing distinct events |
| §16.6 events: optional `value`, `unit` | Removed from event records; use `details` | Simplicity |
| §6 optional Core-side `unit_conversions` | Deferred; exact canonical unit only | Smaller v1 |
| §16.5 response shape | Replaced by §12 | Adds `status`, counts, retry semantics |
| Schema comment "1..5000 atomic batch" | `0..5000`, **partial acceptance** | D4 |
| §17 route name | `/api/v1/ingest/batches` | Approved and implemented |

---

## 15. Decision register

| ID | Question | Decision | Status |
|---|---|---|---|
| D1 | Is `MISSING` a quality value? | No. Three qualities only; missing data is detected separately. | Decided |
| D2 | Connector sends state, or Core infers? | Connector reports what it knows; Core computes freshness; no `OFFLINE` from silence. | Decided |
| D3 | Same key, different values? | First write wins; later record rejected and logged. | Decided |
| D4 | One bad record in a batch? | Partial acceptance with per-record reasons. | Decided |
| D5 | Connector authentication? | Hashed bearer API key per source, scoped, revocable, and rotatable. | Decided and implemented |
| P1 | `event_time` as a separate field? | No; `observed_at` is the event time. | Proposed |
| P2 | Endpoint layout | Single versioned batch endpoint; per-type endpoints deferred. | Implemented |
| P3 | Empty batch | Allowed as keepalive. | Implemented |
| P4 | Unmapped external asset | Reject `ASSET_UNRESOLVED`; no auto-create from records; audit/view support. | Implemented |
| P5 | Unit conversion in Core | Deferred; connector converts. | Decided (deferred) |
| P6 | `source_event_id` | Required for events. | Implemented |
| P7 | Maximum back-date | Default 90 days, nullable per-source override `max_backdate_days` (`TIMESTAMP_TOO_OLD`); natural-key conflict handling still applies. Corrected 2026-12-16 to match the code; owner kept the 90-day default. | Decided and implemented |
| P8 | Path prefix `/api/v1` | `/api/v1/ingest/batches` and source-scoped batch lookup. | Decided and implemented |
| P9 | Sanctioned value corrections | Not in v1. | Open |
| P10 | Deprecation window for old MAJOR | Not defined. | Open |
