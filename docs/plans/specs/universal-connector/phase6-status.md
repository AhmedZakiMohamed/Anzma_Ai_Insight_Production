# Phase 6 status: protocol expansion (milestone 1: MQTT)

Updated 2026-12-14. Offline only: no Docker, no real broker, no real Core/PostgreSQL, no live system, nothing committed.

## CURRENT STATE (read this first; the sections below are the history of each milestone and keep their original wording)

**MQTT: ACCEPTED by the owner on 2026-12-14 AS OFFLINE-VERIFIED** (simulator and offline evidence only; the unverified-live-behaviour list in the acceptance review stays open and is NOT closed by this acceptance). Phase 7 is in the planning stage (`phase7-plan.md`); no Phase 7 code exists. Every owner-approved item from the acceptance review is now implemented:

| Item | Where | Status |
|---|---|---|
| F1 overflow poison message | adapter (`payload.py`) AND shared engine `units.finite()` (proposal 2) | fixed; BACnet had the same exposure, also fixed by the engine change |
| F2 keep-alive | adapter | fixed (simulator-verified) |
| F2 client id: identical-settings instances | runtime `instance_aware` opt-in + adapter (proposal 3) | fixed |
| F2 client id: health vs poll, concurrent health | adapter `-p`/`-h` suffixes + runtime per-instance probe lock (proposal 1) | fixed |
| F3 invalid mapping starts | adapter (`mapping.py`) | fixed |
| F4 DNS, F5 cleartext/TLS policy | adapter (`transport.py`, `config.py`) | fixed |
| F6 counting (superseded, unsolicited, partial) | adapter (`client.py`, `connector.py`, `registration.py`, `transport.py`) | fixed, see "F6 counting milestone" at the end |

**Latest evidence (offline, Python 3.11.9, pytest 9.2.0):** full `tests/unit tests/contract` = **2275 passed, 1 skipped**. MQTT-specific tests: **100** (adapter 28, hardening 23, runtime flow 17, counting 25, contract 7).
Shared-code tests added by the approved proposals: engine `finite()` 33, runtime health lock 12, instance id 7.
Shared code changed (each owner-approved separately): `connectors/engine/units.py` (finite), `connectors/runtime/lifecycle.py` (probe lock, instance id), `connectors/runtime/registry.py` (`instance_aware`). Nothing else outside `connectors/mqtt/`.
Not run, so not claimed: real broker, real TLS broker, Core, PostgreSQL, Docker, any live system. Nothing staged, committed or pushed.

## Earlier-phase acceptance reviewed before starting (from the records, not re-run)

| Phase | Record says | Consequence for Phase 6/7 |
|---|---|---|
| 2 | implementation ACCEPTED; DB integration checks and Docker builds **never run**; full acceptance PENDING | production-readiness blocker (Phase 7) |
| 3 (EBO) | "PENDING OWNER REVIEW" | not claimed accepted here |
| 4 (runtime) | ACCEPTED by owner, offline evidence only | built on |
| 5 (BACnet/IP) | ACCEPTED by owner, offline evidence only; constants unverified against ASHRAE 135 or a real device | interoperability unproven |

## Protocol support matrix

| Protocol | Status | Evidence level |
|---|---|---|
| EBO EWS | Phase 3, acceptance pending owner review | simulator/offline |
| Reference REST | Phase 2, DB/Docker pending | simulator/offline |
| BACnet/IP | Phase 5 accepted (offline) | simulator/offline; unit tests only against its own simulator |
| **MQTT 3.1.1 (subscriber)** | **ACCEPTED (owner, 2026-12-14) as offline-verified; 100 tests** | simulator/offline only; no real broker |
| Modbus TCP/RTU | **not started: blocked on an owner decision** (below) | none |
| OPC UA | not started; needs a third-party library (dependency approval) | none |
| BACnet MS/TP | not started | none |

## Decision recorded

Modbus registers carry no timestamp or quality. The SDK descriptor rule ("an adapter's own clock is not a valid observation time") and the
engine rule (no source time, no record; retrieval time is never substituted) would make a Modbus adapter deliver nothing. Choosing to relax
that rule changes what Core records mean, so it is the owner's decision. The owner chose **MQTT first, no rule change**. Modbus waits for a
timestamp policy decision.

## What was built (`connectors/mqtt/`)

`codec.py` (MQTT 3.1.1 subset; the only encoders are CONNECT, SUBSCRIBE, PUBACK: no PUBLISH can be built), `transport.py` (TCP/TLS, verified
certificate and host name, shared outbound range policy), `client.py` (bounded listen window, error classification), `config.py`, `payload.py`
(the JSON payload convention), `connector.py`, `mapping.py` (shared engine mapping, format `mqtt-site-mapping/1`), `registration.py`,
`simulator.py` (loopback broker, test-only), `manifest.json`, `descriptor.json`. One line added to `runtime/builtin.py`.

Shared, unchanged: SDK, engine (`normalize_readings`, `build_batches`, `deliver_batches`), runtime, Core ingestion 1.0, `app/`.

Behaviour: each poll opens one connection, subscribes to exactly the topics in the approved mapping (no wildcards), keeps the latest message
per topic in a bounded window, disconnects. TLS is on by default. A password secret reference is required (anonymous brokers unsupported).
The publisher's own timestamp is the only sample time; missing/zone-less/future timestamps, missing state, non-numeric values and silent
topics are dropped and counted. Quality only through the approved mapping's explicit rules.

## Evidence (offline, this session's venv: Python 3.11.9, pytest 9.2.0)

- `tests/unit/test_mqtt_adapter.py` (27), `tests/unit/test_mqtt_runtime_flow.py` (13), `tests/contract/runtime/test_mqtt_contract.py` (7).
- Full `tests/unit tests/contract`: **2170 passed, 1 skipped** (includes the EBO golden baseline, REST, BACnet, runtime regression).
- Flow covered: telemetry reaches the fake Core through the shared pipeline; credential isolation across instances; wrong password opens the
  circuit; Core down then recovery; Core rejection; broker outage then recovery; only CONNECT/SUBSCRIBE/DISCONNECT sent; unapproved or
  altered mapping refused; MQTT and BACnet in one runtime.

## Limitations and unverified

1. Simulator and adapter share one author (as with BACnet): a shared misreading of MQTT would not surface. No run against a real broker
   (Mosquitto, EMQX, a vendor gateway) and no real TLS broker; TLS path is code-reviewed only, not exercised.
2. The payload convention is ours. A real publisher will need to emit it or sit behind a translating gateway; Sparkplug B and vendor
   payloads are unsupported.
3. QoS 0 subscription: messages published while the poll is not connected are not seen (only the retained value). Not suitable for event
   streams; this is a current-value adapter.
4. Retained messages re-deliver the same timestamped value on every poll. Core's duplicate handling (read in `app/boxes/ingestion`, not run)
   is expected to absorb it; not verified against PostgreSQL.
5. Poll-and-reconnect, not a persistent subscription; no checkpoint (nothing to replay).
6. IPv6 broker literals unsupported; no client certificates (password auth only).
7. Core, PostgreSQL, Docker not exercised; images do not include `connectors/mqtt`. `graphify update .` not run (tracked graph files untouched).
8. No Site Mapping was created or approved for real use; test mappings are synthetic temp files.

Acceptance: **PENDING OWNER REVIEW** (see the hardening milestone below; the numbers above are from before it).


## Hardening milestone (owner-approved after the acceptance review; adapter and MQTT tests only)

Scope kept: only `connectors/mqtt/` and the MQTT tests changed (file-hash comparison of `connectors/`, `tests/`, `docs/` before and after: 12 files in
`connectors/mqtt` and the MQTT tests, plus one new test file; nothing else). SDK, engine, runtime, Core, ingestion contract and other adapters untouched.
No staging, commit, push or branch change; `graphify update` not run; no Docker, PostgreSQL, real broker, EBO or Core.

| Review finding | Change | Evidence |
|---|---|---|
| F1 overflow poison message | `payload.py`: a numeric value must convert to a finite float, else `value_out_of_range` (dropped and counted) | flow regression: 400-digit and 1e999 retained values, 3 polls, instance stays RUNNING, healthy topic delivered each time; unit tests |
| F2 keep-alive | `keepalive_seconds` (1-600, default 30) in CONNECT; PINGREQ every half keep-alive; PINGRESP required within `timeout_seconds`, else retryable TIMEOUT | simulator now enforces 1.5x keep-alive; 3 s window with 1 s keep-alive survives (>= 4 pings); `ignore_pings` fails at about 0.8 s, not at the 5 s window |
| F2 client id | derived `anzma-<10 hex>` (at the time of this milestone from broker, username and mapping; now from the runtime's instance id, broker and username) or explicit `client_id` (1-20 chars); sessions use `-p` (poll) / `-h` (health) suffixes; all within the spec's 23-character minimum | simulator models takeover (MQTT-3.1.4-2): two instances do not take each other over; health during a poll does not; a forced shared id drops the first session and is reported as retryable CONNECTION |
| F3 mapping | `mapping.py` refuses wildcard, wildcard-only, empty, over-256-byte, wrong-prefix ids and more than 1000 points at load (messages name the entry number) | 5 bad mappings now fail `start` with FAILED and send nothing |
| F4 DNS | every resolved address is tried (max 8) in one deadline, each getting an equal share; a name that resolves to ANY forbidden address is refused before any connection | fallback to the second address; hostile-resolution and black-hole tests |
| F5 policy | `tls=false` now also needs `allow_cleartext=true`, and the transport refuses cleartext to any public/global address. TLS is allowed on any port (the password is sent only after the server proves its identity). No other relaxation | config and transport tests; mutation checks |
| F6 simulator/tests | simulator: keep-alive enforcement, `ignore_pings`, takeover, byte-level fragmentation, optional TLS | see below |

Descriptor limitation text updated (derived client id, cleartext rule, finite-float rule); `registration.OPTIONAL` gained `keepalive_seconds` and `allow_cleartext`.
The contract test's `hashlib` ban now exempts only `config.py` (client-id derivation); every other adapter file is still barred from hashing.

### Evidence (offline, Python 3.11.9, pytest 9.2.0)
- MQTT tests: **72** (adapter 28, hardening 23, runtime flow 14, contract 7); all pass.
- Full `tests/unit tests/contract`: **2195 passed, 1 skipped** (was 2170/1), including the EBO golden baseline, REST, BACnet and runtime suites.
- TLS on loopback in the suite (throwaway certificates from the local `openssl`; skipped if absent): trusted CA + matching IP name works end to end; no CA, a different CA
  and a hostname mismatch are refused with no MQTT byte and no password sent. A source test forbids `CERT_NONE`, `check_hostname = False` and unverified contexts.
- Mutation check (temporary, reverted, files verified identical afterwards): removing the overflow guard, PINGREQ, the role suffix, mapping validation, DNS fallback, the
  cleartext public-address refusal, the cleartext opt-in, or TLS verification each makes at least one test fail.
- Fragmented packets (1, 2 and 7 byte chunks; a 7 KB message in 500-byte chunks) reassemble; an oversized packet is a PROTOCOL error. No-PUBLISH guarantee unchanged and still tested.

### Remaining limitations (additional to the list above)
1. ~~Two instances with IDENTICAL broker, username and mapping path share one derived client id~~ FIXED afterwards (owner-approved proposal 3): the runtime passes the instance id to adapters that opt in; the MQTT id is derived from it. Still open: two separate runtimes using one instance id against one broker (set `client_id`).
2. ~~Two simultaneous health sessions of one instance share the `-h` id~~ FIXED afterwards in the runtime (owner-approved proposal 1: per-instance probe lock over `health()`, `test_connection()` and the scheduled health run; see `phase6-shared-code-proposals.md`). Two instances with identical settings still share ids (proposal 3, not implemented).
3. ~~`finite()` in the shared engine still raises on huge ints~~ FIXED afterwards in the engine (owner-approved proposal 2, see `phase6-shared-code-proposals.md`); the MQTT adapter's own guard stays as defence in depth.
4. Keep-alive and takeover are simulator-modelled from the spec; real brokers (timing tolerance, takeover details) are unverified.
5. TLS is exercised with a self-made CA on loopback only: no real broker, no revocation checking, no client certificates, no TLS versions/ciphers beyond Python's defaults (TLS 1.2+).
6. A public broker is reachable only over TLS, on any port; private and loopback brokers are reachable on any port (documented boundary, not narrowed).
7. All earlier limitations 1 to 8 still apply (simulator written by the same author; no real broker or Core; Docker images do not include `connectors/mqtt`).

Acceptance: **ACCEPTED by the owner on 2026-12-14 as offline-verified** (see CURRENT STATE at the top; live-broker, TLS-broker, Core/PostgreSQL and Docker evidence remain open).


## F6 counting milestone (owner-approved, adapter only; MQTT files and MQTT tests only)

Scope check (file hashes of `connectors/` and `tests/` before and after): changed `connectors/mqtt/client.py`, `connector.py`, `registration.py`, `simulator.py`, `transport.py` and the new
`tests/unit/test_mqtt_counting.py`. Nothing else. No staging, commit, push or branch change.

**What is counted** (a received message is counted exactly once: `received == len(messages) + superseded + ignored`):

| Category | Counter | Reported as | Effect on the run |
|---|---|---|---|
| Superseded: an earlier message of a mapped topic replaced by a later one in the window | `superseded_messages` | `notes=` in the run detail | informational; run stays complete; latest still wins (delivery unchanged) |
| Unsolicited: a message for a topic that was not subscribed | `unsolicited_messages` | `notes=` | informational; the message is dropped as before |
| Partial: a packet only half received when the window ran to its end | `partial_message_at_deadline` | `problems=` | run is incomplete (data may be missing) |
| Connection lost mid-window | (unchanged: the WHOLE poll fails, retryable CONNECTION) | failure text: "(after N message(s) covering M of K topic(s); none were delivered)" | backoff/circuit logic still sees the outage; the runtime stores the message text, so the counts are visible in `last_error.message` |

Units: `no_message` counts POINTS; the new counters count MESSAGES. A topic can appear in both (e.g. a partial packet for a topic that then also shows as `no_message`); that is two different facts.

**Decisions taken by the implementer within the approval (owner may change):**
1. Unsolicited messages no longer count toward `max_messages` (the cap applies to MAPPED messages). A flood of `max_messages` unsolicited messages still ends the window and is reported as truncated. Previously a flooding broker could fill the cap and starve the mapped topics.
2. Mid-window connection loss stays a whole-poll failure (partial delivery would hide outages from backoff and the circuit).
3. Cap vs completion: when the last wanted topic arrives at the same moment the cap is reached, the poll is no longer flagged truncated (nothing was cut off). A cap that stops the window before every topic has answered is still truncated.
4. `pending_bytes()` is an optional method on the MQTT transport; a transport without it reports no partial message.

**Behaviour that was already there and is now documented, not changed:** the window ends as soon as every mapped topic has answered, so messages queued behind the last needed one are never read and therefore never counted
(a current-value poll, not a stream). Counters describe what was read. A partial packet is only flagged when the window ran to its natural end; unread bytes after an early finish are not "partial".

**Evidence:**
- `tests/unit/test_mqtt_counting.py` (25): counts and the exactly-once invariant over 6 parameter combinations, latest-wins unchanged, only the final message per topic parsed (a superseded invalid payload is not counted as invalid),
  cap rules (unsolicited do not use it; flood ends the window; mapped cap still applies), partial packet with a real TCP tail, mid-window drop text, notes and partial in the run detail through the runtime, no decoration of pre-subscription failures,
  and four deterministic scripted-transport tests for the partial-packet rule.
- Test-first: 21 of the first 26 tests failed before the implementation. Seven later failures were wrong test assumptions about arrival order (the early-finish rule above), fixed in the tests, not by weakening the code.
- Mutation checks (temporary, reverted, files verified identical): never counting superseded, counting unsolicited toward the cap, never detecting partial, flagging partial after an early finish, dropping the loss context, dropping `notes` from the run detail,
  and not reporting unsolicited each make at least one test fail. One mutation (partial flagged after an early finish) first SURVIVED because TCP timing decides what sits in the buffer; the deterministic scripted-transport tests were added and now catch it.
- Full `tests/unit tests/contract`: 2275 passed, 1 skipped.

**Remaining limitations after F6:**
1. Counting is simulator-verified. Real brokers batch, redeliver (QoS 1 DUP) and order messages in ways the simulator does not model; a QoS 1 redelivery would count as superseded (the DUP flag is not read).
2. Messages that arrive after every topic has answered are neither read nor counted (see above).
3. A broker that drops the connection mid-window loses the messages already read in that poll (by design, decision 2); the next poll starts again from the retained values.
4. All earlier limitations that mention a real broker, real TLS, Core, PostgreSQL, Docker images (`connectors/mqtt` is not in them) and "written by the same author" still apply. Two SEPARATE runtimes using one instance id against one broker still need an explicit `client_id`.
5. Ingestion duplicate handling of repeated retained values is read from Core code only, not run.
