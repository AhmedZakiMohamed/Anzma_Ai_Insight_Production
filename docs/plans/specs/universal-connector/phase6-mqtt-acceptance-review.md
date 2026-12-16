# Phase 6 MQTT adapter: focused acceptance review (read-only)

> **Update after ALL approved follow-up milestones (hardening, engine `finite()`, health lock, instance-id flag, F6 counting).** Every finding below is now addressed. The text from "Verdict" onward is the
> ORIGINAL review, kept unchanged as the record of what was found. This block is the current position. **Owner decision 2026-12-14: MQTT ACCEPTED AS OFFLINE-VERIFIED.** This is acceptance on simulator and offline evidence only; the unverified live behaviour below remains open.

| Finding | Status now | Where / evidence |
|---|---|---|
| F1 overflow poison message | fixed twice: adapter guard and shared engine `finite()` (BACnet had the same exposure: a 200-byte unsigned reply stopped the instance; now covered) | `tests/unit/test_engine_finite_overflow.py` (33, red before the fix), MQTT poison regression over 3 polls |
| F2 keep-alive | fixed (PINGREQ/PINGRESP, response timeout), simulator-verified | hardening tests; simulator enforces 1.5x keep-alive |
| F2 client id, health vs poll | fixed: `-p`/`-h` roles, plus a per-instance probe lock over `health()`, `test_connection()` and the scheduled health run | `tests/unit/test_runtime_health_lock.py` (12; 7 fail with the lock disabled) |
| F2 client id, identical-settings instances | fixed: runtime passes the instance id to adapters that opt in (`instance_aware`); MQTT derives the id from it | `tests/unit/test_runtime_instance_id.py` (7) and MQTT flow tests (no takeover, stable across restart) |
| F3 invalid mapping runs forever | fixed: refused at load | flow tests |
| F4 first DNS address only | fixed: all addresses, shared deadline, any forbidden address refuses the name | hardening tests |
| F5 cleartext and port policy | enforced: opt-in plus no public cleartext; TLS on any port (documented) | hardening tests, mutation checks |
| F6 counting gaps | fixed: superseded and unsolicited counted as notes, partial packet as a problem, mid-window drop described in the failure text | `tests/unit/test_mqtt_counting.py` (25); see `phase6-status.md`, "F6 counting milestone" |
| Test gaps (keep-alive, takeover, fragmentation, TLS success, hostile numbers) | closed in the suite, simulator-based; TLS uses real loopback certificates | hardening tests |

**Evidence for a re-review (offline, Python 3.11.9, pytest 9.2.0):** full `tests/unit tests/contract` = **2275 passed, 1 skipped**; MQTT tests = 100 (adapter 28, hardening 23, runtime flow 17, counting 25, contract 7).
Shared code changed, each by separate owner approval: `connectors/engine/units.py`, `connectors/runtime/lifecycle.py`, `connectors/runtime/registry.py`. SDK, Core, ingestion contract, other adapters: untouched.
Behaviour decisions made by the implementer inside those approvals (owner may reverse): wait-timeout results of the health lock (stale/BUSY), unsolicited messages not counting toward the cap, cap-versus-completion ordering. They are listed in
`phase6-shared-code-proposals.md` and `phase6-status.md`.

**What this still does NOT show (unverified live behaviour, unchanged):** interoperability with any real broker (keep-alive tolerances, takeover details, QoS 1 redelivery, message ordering); a real TLS broker and customer CA; Sparkplug or vendor payloads;
Core and PostgreSQL handling of repeated retained values; resource use under sustained polling; Docker images (`connectors/mqtt` is not in them). The codec, simulator and tests share an author, so a shared misreading of MQTT would not surface;
hand-derived byte vectors for CONNECT and SUBSCRIBE are the only independent check. Two separate runtimes sharing one instance id against one broker need an explicit `client_id`.

**Recommendation to the owner:** the code and offline evidence now support acceptance of the MQTT adapter AS AN OFFLINE-VERIFIED ADAPTER, with the unverified list above kept open. The most valuable next evidence is independent: one run against a real broker
(for example a local Mosquitto, which needs your authorization and is not a customer system) with TLS, and a Core/PostgreSQL integration run. Phase 7 should not start until you have reviewed and decided on acceptance.

---

## Verdict

**Not ready for acceptance as it stands. Two defects need a fix first** (F1, F2). Four further findings should be fixed or consciously
accepted (F3 to F6). The remaining design is sound for offline acceptance once F1 and F2 are closed and re-tested. Acceptance remains the owner's call.

## Findings (most severe first)

**F1. One bad retained message stops the whole instance (poison message). VERIFIED end to end.**
A payload `{"value": 1000...0 (400 digits), ...}` parses (Python accepts it), then `engine/units.finite()` calls `math.isfinite(int)`, which
raises `OverflowError`. The runtime classifies it UNCLASSIFIED (non-retryable), so the circuit opens at once: probe result
`state FAILED, 'OverflowError: int too large to convert to float'`, and **0 records reached Core, including the healthy topic in the same
poll**. A retained poison message would re-trigger it after every operator reset. Any publisher on a mapped topic can cause this.
Fix options: (a) adapter-side, in `payload.py`: reject ints/floats that do not convert to a finite float (small, in scope);
(b) engine-side, `finite()` catches OverflowError (shared code, affects every adapter: needs separate approval). Recommend (a) now, (b) as a proposal.

**F2. Keep-alive violation and shared client id. CODE (spec) + VERIFIED values.**
- CONNECT sets keep-alive 30 s but the client never sends PINGREQ (`PINGREQ_PACKET` is defined and unused) while `listen_seconds` may be up to
  60 s. MQTT 3.1.1 s3.1.2.10: the client must send a control packet within the keep-alive period; a broker may drop it at 1.5x (45 s). A
  real broker will disconnect a listen window above about 45 s, surfacing as CONNECTION errors. The simulator never enforces keep-alive, so tests cannot see this.
- The default `client_id` is the constant `anzma-connector` for every instance. s3.1.4: a second connection with the same client id makes the
  broker disconnect the first. Two MQTT instances on one broker (or an operator `health()` while a poll runs: `lifecycle.health()` is NOT
  serialized with the scheduled run, VERIFIED by reading `lifecycle.py` 201-262) would kick each other off. Not run against a real broker (UNVERIFIED).
Fix: default client id derived per instance (e.g. from instance id plus a random suffix per session), either send PINGREQ or set keep-alive above the
maximum listen window (keep-alive = max(listen_seconds*2, 60)), and add simulator behaviour that enforces both.

**F3. A wholly invalid mapping runs "successfully" forever. VERIFIED by test.** A mapping with wildcard point ids (`mqtt:site/#`) is accepted at
start; every run returns ok with `invalid_point_id` only in the detail text, nothing is sent and the instance never fails. Wildcards are rejected
at read time, not at mapping load. Fix: validate point ids in `build_sync` and fail configuration (a mapping the adapter cannot ever read is a config error).

**F4. Only the first DNS address is tried. VERIFIED.** Connecting to `localhost` hit `::1` first and was refused although the IPv4 listener was up
(no fallback). Not a security issue; an availability one on dual-stack names. The checked address is the one connected to (no resolve-then-reconnect gap): good.

**F5. Cleartext and port policy. CODE.** `tls=false` is accepted in any deployment and the password then travels in clear; no allowed-port policy,
so a configured broker address can be any port on any non-link-local host (private and loopback allowed, as the REST adapter; the runner's
`ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS` allowlist is not consulted). Operator-configured, so a policy gap rather than an exploit. Phase 7 should decide
a production rule (e.g. cleartext only with an explicit, audited override).

**F6. Counting gaps. CODE.** Superseded messages (several per topic in one window), messages for unsubscribed topics (`ignored`) and a mid-window
connection drop (whole poll fails, partial messages discarded) are not reported in the run detail; ignored messages count toward `max_messages`.
Behaviour is safe (nothing sent unverified) but less observable than the "drop and count" principle.

Minor: CONNACK session-present with clean session and fixed-header reserved flags of non-PUBLISH packets are not validated (lenient); MAX_PACKET is 256 KiB
vs the spec's 256 MB, so a larger retained payload is a protocol error; the simulator and codec share `_remaining`/`split_packet`.

## Review items 1 to 8

**1. Protocol correctness.** CONNECT matches a hand-derived MQTT 3.1.1 byte vector (VERIFIED: `10 13 0004 4d515454 04 c2 001e ...`); SUBSCRIBE matches a
hand vector with 2 filters (VERIFIED, `82 0c ...`); PUBACK/PINGREQ known bytes (tests); QoS 1 PUBLISH with retain decodes correctly (VERIFIED).
Remaining-length encode/decode covers the spec boundaries 0, 127, 128, 16383, 16384, 262143 and rejects over-long encodings (tests).
PUBLISH arriving before SUBACK (allowed by s3.8.4) is handled. Topic names with wildcards or invalid UTF-8 from the broker are rejected.
Gaps: F2; keep-alive/ping, fragmented-packet reassembly across `recv` calls is code-reviewed but not exercised by a test (the simulator writes whole packets).

**2. CONNECT/SUBSCRIBE/PUBACK and read-only.** The only encoders are `encode_connect`, `encode_subscribe`, `encode_puback`; no PUBLISH builder exists (contract
test, VERIFIED). Simulator logs show only CONNECT/SUBSCRIBE/DISCONNECT were sent (test). Residual: a broker-side ACL is the real authorization; this
adapter only limits what it asks for.

**3. TLS.** VERIFIED on loopback with throwaway certificates (real TLS stack, no broker): trusted CA with matching IP SAN connects; no CA given
(system store) refused; different CA refused; trusted CA but certificate for another host name refused (hostname check active). `create_default_context`
gives CERT_REQUIRED, check_hostname True, minimum TLS 1.2 (VERIFIED). Test suite itself only covers "plain broker fails TLS default"; the probes above are not yet in
the suite. Not verified: a real broker (cipher/ALPN quirks), client certificates (unsupported), revocation (not checked).

**4. Outbound policy.** Link-local (incl. 169.254.169.254), unspecified, multicast refused, checked on the resolved address actually connected to (tests + CODE).
Private/loopback allowed by design. See F4, F5.

**5. Exact-topic authorization.** Subscriptions are built only from mapped point ids; wildcard ids are unreadable (`invalid_point_id`); unsubscribed topics from a
broker are ignored (tests). Gap: F3.

**6. Timestamp, quality, invalid payload.** Only the publisher's timestamp is used; missing or zone-less timestamps, future beyond 5 min, non-numeric values and
unmapped/missing state are dropped and counted (tests, flow test checks Core output). Retained stale values keep their old time (no staleness cut-off exists
in the adapter or engine; downstream freshness handles it, UNVERIFIED against Core). Gap: F1 (number overflow), F6.

**7. Runtime/engine integration.** Adapter uses the engine's `normalize_readings`, `build_batches`, `deliver_batches` and mapping objects (contract test); the runtime,
engine and `app/` contain no MQTT branch (contract test); credentials via secret references, isolated per instance, not in status or repr (tests). Full offline suite
passed 2170/1 skipped before this review. Gap: health not serialized with runs (F2).

**8. Test coverage and shared-assumption risk.** 47 MQTT tests. Same author wrote codec, simulator and tests; the simulator reuses the codec's `_remaining` and
`split_packet`, so a framing misreading would cancel out. Mitigations this review added: hand-derived vectors for CONNECT and SUBSCRIBE. Not covered: keep-alive,
duplicate client id, fragmented packets, TLS success path, hostile payload magnitudes (F1), SUBACK for a subset, brokers that close after CONNACK mid-window.
An independent broker (Mosquitto etc.) or capture is still needed for interoperability (UNVERIFIED).

## Unverified live behaviour (cannot be claimed)
Real broker interoperability; keep-alive and client-id takeover behaviour; TLS with the customer's broker and CA; Sparkplug/vendor payloads; Core duplicate handling of
repeated retained values against PostgreSQL; resource use under sustained polling.

## Recommendation
Next authorized milestone: a small, adapter-only "MQTT hardening" change set limited to `connectors/mqtt/` and its tests: F1(a), F2, F3, plus new tests
(keep-alive and client-id behaviour in the simulator, TLS positive/negative on loopback, hostile numbers), then re-review. Engine `finite()` (F1b) and any lifecycle
health serialization go to you as separate proposals because they touch shared code. Then Phase 7. Nothing has been changed yet.
