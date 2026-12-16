# Phase 7, P7-2 first slice: status

Updated 2026-12-14. **Implemented and verified OFFLINE (loopback and throwaway material only). Acceptance PENDING OWNER REVIEW.** Authorized by the owner as "the P7-2 first slice only": C1 egress inventory tests, D1 cross-adapter secret canary sweep, A1 operator TLS, A4 operator audit log, under decisions D10 to D14 (`phase7-p72-plan.md` section 4a).
**Not done (not authorized, not started):** A2 failed-authentication throttling, A3 connection and request limits, A5 named tokens with roles, B1 to B5 file integrity and production policy mode, C2 runtime egress allowlist, C3 and C4 adapter or shared-code changes, D2 to D4, E supply chain, F threat model, findings register upkeep and the independent review. D6 to D9 remain pending. P7-2 is therefore NOT complete and the platform is NOT declared production-ready.

## What changed
- `connectors/runtime/operator_api.py` rewritten (TLS, audit, safer logging); `connectors/runtime/service.py` extended (transport settings, snapshot field). Nothing else in the runtime, no change to the SDK, engine, Core, ingestion contract 1.0 or any adapter.
- New tests: `test_runtime_operator_tls_audit.py` (39), `test_egress_inventory.py` (76), `test_security_canary_sweep.py` (13) = 128, plus TLS helpers in `tests/fixtures/service_support.py`.

## A1 Operator surface TLS (decision D10)
| Variable | Meaning |
|---|---|
| ANZMA_OPERATOR_TLS_CERT_FILE, ANZMA_OPERATOR_TLS_KEY_FILE | server certificate chain and private key (PEM, mounted files); must be set together |
| ANZMA_OPERATOR_TLS_CLIENT_CA_FILE | optional: require and verify client certificates against this CA (mutual TLS) |
| ANZMA_OPERATOR_INSECURE_HTTP | `1` or `true`: development-only plain HTTP; logged as a WARNING containing "INSECURE"; cannot be combined with TLS |
Rules, all checked before anything starts (a bad setting never leaves the state lock taken or an instance running; exit code 2 from the process):
- TLS uses the standard library only, TLS 1.2 or newer, certificate and key loaded from files; load errors never name a path or show key material.
- Plain HTTP is served only on loopback (`127.0.0.0/8`, `::1`, `localhost`). Any other bind address without TLS is refused unless the insecure flag is set.
- The handshake runs in the per-connection thread under a 10 second bound: a stalled or silent client does not block others (tested with 5 stalled sockets). Plain HTTP sent to a TLS port gets no answer and leaks nothing.
- With a client CA, a client without a certificate, or with one from another CA, is refused at the handshake and an `operator.auth_failure` audit line is written. The bearer token is STILL required: a client certificate alone is not authorization in this slice.
- The snapshot reports `service.operator_transport`: `tls`, `mtls`, `http-loopback` or `http-insecure`.
- Certificate renewal or rotation needs a service restart. No revocation list support.

## A4 Operator audit log
Logger `anzma.connectors.audit` (separate so it can be routed on its own). One line per control request (POST: start, stop, reset, test-connection, plus unknown or rejected control requests and other methods) and per authentication failure (bad or missing token, and mTLS handshake failures):
`audit event=<operator.action|operator.auth_failure> actor=<operator|-> action=<start|stop|reset|test-connection|tls_handshake|instances|instance|action|unknown> instance=<id|-> outcome=<ok|denied|not_found|rejected|conflict|failed|error> status=<http status> caller=<address>`
Every value is a fixed word, a validated instance id, a status number or the peer address; the supplied token, headers, bodies, raw paths and query strings never appear (tested with forged paths containing line breaks and a body containing a password). Reads (GET) and `/livez` are not audited as actions. The previous request log line now prints a route label instead of the raw path.
**Limit:** `actor` is the constant `operator` because there is one shared token. Decision D11 asks for the actor to be the token's name; that arrives with A5 (named tokens and roles), which is NOT part of this slice. Until then the log says that an operator acted, not which person.

## C1 Egress inventory (pinned by tests; no packet leaves the machine)
Reachable today per destination class (the tests assert this matrix, so a future change must update it on purpose):
| Destination | MQTT (TLS) | MQTT (cleartext) | BACnet | REST | EBO | Core sink |
|---|---|---|---|---|---|---|
| loopback | yes | yes | yes | yes | yes | yes (HTTP allowed) |
| private (RFC 1918) | yes | yes | yes | yes | yes | HTTPS only |
| link-local, metadata (169.254.x.x) | no | no | no | no | **yes** | HTTPS only, no check |
| unspecified, multicast | no | no | no | no | **yes** | HTTPS only, no check |
| public | yes | no | yes | yes | yes | yes (HTTPS) |
Findings: **S-7a** EBO has no destination check (the real EBO client was driven with every socket connect replaced by a recorder: it attempts the connection to a configured link-local address). **S-7b** REST checks the peer only after the TCP connection is made and before any bytes or the token are sent. **S-7c** the Core sink has no destination policy (the Core URL is operator-controlled; HTTPS is required outside loopback). **S-7d (minor)** BACnet's refusal text is re-wrapped, so the reason shows only as "TransportError". **Correction to my earlier plan:** BACnet DOES refuse link-local, unspecified, multicast and broadcast addresses (at configuration and again after name resolution); the plan wrongly said it had no check and is corrected. No adapter was changed.

## D1 Secret canary sweep
Canaries were planted as the MQTT password, REST token, EBO password, Core API key and operator token, plus a payload canary inside MQTT telemetry. All four registered adapters ran together through the real runtime service (instance files, secret files, operator surface, state file) in nine scenarios: healthy; vendors failing with 401, with 500, with garbage and with a redirect (the vendor double echoes the Authorization header and request back); the Core rejecting with 401, with 503, with garbage (the Core double echoes credentials); and an unapproved mapping with an unbuildable EBO client whose error text contains the real password. Collected after each scenario and checked for every canary, its URL-encoded, base64, upper- and lower-case forms and the generic `CANARY-` marker: all log records with exception text, process stdout and stderr, every operator response (also for forged and near-miss tokens and a path containing the token), the in-memory instance status including stored error messages (captured before any operator action), the state file, reprs of the service, instances, config, secret store and sink, and everything delivered to the fake Core.
**Result: no canary appeared anywhere in any scenario. No adapter finding was raised by the sweep.**
Not covered, so not claimed: the real EBO SOAP client against a real server (the sweep uses a stub client whose errors carry the password), real vendor error texts, process memory and core dumps, container inspection, backups and anything outside this process. S-9 is therefore reduced, not closed.

## Evidence (offline; Python 3.11.9, pytest 9.2.0)
- 128 new tests; with the P7-1 operator and service tests re-run together: 165 passed twice. Full `tests/unit tests/contract`: **2509 passed, 1 skipped** (previous 2381 plus 128). The suite now takes about 200 s (was about 135 s) because the sweep runs nine full services (about 60 s).
- Mutation checks (temporary, each reverted, files verified identical): TLS certificate without key accepted, plain HTTP beyond loopback allowed, client certificates not required, insecure flag combinable with TLS, TLS context never applied, raw path logged, control actions not audited, authentication failures not audited, operator logging the Authorization header: each makes a test fail. Sweep detection power: stored error not redacted, operator token logged, a vendor secret logged at start, and the Core key placed in a delivery error each make the sweep fail, while the same Core wording WITH the sink's own masking stays clean (control).
- How the sweep was corrected: my first collection ran the operator reset and start actions before capturing the in-memory status, and reset clears the stored error, so it never saw raw stored errors. A mutation that should have leaked passed, which exposed this; the capture now happens first and a test asserts that the Core error text really reached the stored error. One earlier mutation run ran no tests (a `-k` filter with underscores against hyphenated ids) and was discarded. Exposing the stored message in the operator view is not detected by the sweep alone (the message there is already masked); it is caught by the P7-1 operator test, verified.

## Decisions the implementer made inside the approval (owner may change any)
1. Plain HTTP on loopback needs no flag; the insecure flag is also accepted on loopback (logged as a WARNING).
2. The mTLS handshake failure is audited; plain-TLS handshake failures are not (scanner noise).
3. A client certificate does not replace the bearer token.
4. GET reads are not audited as actions.
5. The generic request log prints a route label, and the server's default stderr traceback on a connection error is replaced by a one-line log of the error type.
6. Other HTTP methods now answer 405 (authenticated) or 401 with the same JSON shape.
7. The TLS key file's own permissions are not checked yet (B1, not in this slice); the production policy mode (D13) is not built, so the loopback and insecure-flag rules apply in every mode.
8. Environment variable names above and the audit field vocabulary.

## Findings register (my assessment; no independent review yet)
| ID | State after this slice |
|---|---|
| S-1 plain HTTP | mitigated by A1 when TLS is configured; plain HTTP remains available on loopback and with the development flag |
| S-2 no throttling, S-3 no connection cap | open (A2, A3) |
| S-4 no audit | partly addressed: audit exists, actor is not individual (A5) |
| S-5, S-6, S-13 file integrity and paths | open (B) |
| S-7 egress | measured and pinned; corrected for BACnet; EBO gap open (C3 separate approval) |
| S-8 runner coupling | open (C4 separate approval) |
| S-9 secret redaction | no leak found in the covered scenarios; not closed (limits above) |
| S-10, S-11 Core key and token handling | open (D3, D4) |
| S-12 dependencies | open (needs D6) |
