# Phase 7, P7-2 Security: plan

Status: **PLAN. Decisions D10 to D14 APPROVED by the owner on 2026-12-14 as recommended (section 4a). The owner approved the FIRST SLICE ONLY (C1 egress inventory tests, D1 cross-adapter secret canary sweep, A1 operator TLS, A4 operator audit log) on 2026-12-14; it is implemented offline, acceptance pending owner review: see `phase7-p72-slice1-status.md`. The rest of P7-2 (A2, A3, A5, B1 to B5, C2 to C4, D2 to D4, E, F) is NOT authorized and has not started.** D6 to D9 remain pending. No code, configuration, image or live check was made for this plan (read-only inspection of the repository).
Evidence labels: CODE (read in this session), VERIFIED (a test ran), UNVERIFIED (needs a tool or system not yet authorized). Severities are MY ASSESSMENT from reading code, not an independent review; the independent review is part of this package.

Context: P7-1 (runtime service) is accepted as offline-verified. P7-2 hardens what exists; it does not add features. It must not change ingestion contract 1.0, Core, or the read-only boundary, and must not change adapters or other shared code (SDK, engine) without a specific approval.

## 1. What is being protected

| Asset | Where it lives today |
|---|---|
| Vendor and broker credentials | mounted secret files (production) or environment (dev), resolved at instance initialisation, held in the built connector |
| Core ingestion API key | same secret store, read once at service start, held by the Core sink |
| Operator token | same secret store, read once at service start |
| Source integrity (approved Site Mappings) | files named by instance settings; approval is digest-bound and limited to the one named approver (engine rule) |
| Instance configuration | JSON files in the config directory (not approval-gated) |
| Runtime state | `state.json` and `runtime.lock` in the state directory |
| Telemetry in flight | adapter -> runtime -> Core over HTTPS (HTTP only on loopback) |
| Availability of polling | the process, the scheduler, the operator surface |

Trust boundaries: (1) the operator network to the operator surface; (2) the host filesystem (config, secrets, state directories) to the process; (3) the process to vendor systems (egress); (4) the process to Core; (5) the container or host to its neighbors.
Out of scope for P7-2: Core's own security, vendor system security, physical security, and any write or control path (none exists).

## 2. Current state: findings from reading the code

| ID | Finding | Evidence | Assessed severity |
|---|---|---|---|
| S-1 | The operator surface is plain HTTP with one static bearer token. On any shared network the token and every status response travel in clear. | `operator_api.py` (stdlib `ThreadingHTTPServer`, no TLS) | High if reachable beyond the host or a private segment, otherwise Medium |
| S-2 | No throttling or lockout of failed token attempts. The token is only length-checked (at least 32 ASCII characters), not for randomness. | `service.py` `MIN_TOKEN_LENGTH`, `operator_api.py` | Medium to Low (guessing a long random token is infeasible; a weak chosen one is not) |
| S-3 | The operator server starts one thread per connection with no cap; the only bound is a 10 second socket timeout. Many slow connections can exhaust threads. | `operator_api.py` (`daemon_threads`, `timeout = 10`) | Low to Medium (internal network) |
| S-4 | No operator audit record. Actions are logged as method, path and status only, and with a single shared token there is no actor identity. | `operator_api.py` `_json` logging | Medium for accountability |
| S-5 | Instance files are not approval-gated: whoever can write the config directory can repoint an instance at another host, set `verify_tls=false` (EBO adapter) or `allow_cleartext=true` (MQTT adapter), or name any readable path as `mapping_path`, `state_path` or `ca_file`. No startup check that the directory and files are not group- or world-writable. | `instance_files.py`, adapter `OPTIONAL` settings | Medium (mitigated only by deployment permissions) |
| S-6 | State and lock files use fixed names; the temporary state file is opened with create and truncate and follows a symlink. The state directory is created 0700 only if it did not exist; an existing loose-permission directory is not checked. | `state_store.py` | Low |
| S-7 | Egress policy is not uniform. REST and MQTT refuse link-local, metadata, unspecified and multicast peers (MQTT also bars cleartext to public addresses); REST checks the peer after the TCP connection and before any request bytes or the token. BACnet refuses link-local, unspecified, multicast and broadcast device addresses at configuration and again after name resolution (inline check, IPv4 only). The EBO adapter has no peer-class check: a configured host is contacted as given (pinned by tests, see `phase7-p72-slice1-status.md`). **CORRECTION 2026-12-14:** the first version of this row said BACnet also had no check; that was wrong (my search looked only for `peer_blocked`). | `peer_blocked` users: `reference_rest`, `mqtt`; `bacnet_ip/transport.py`; none in `ebo_ews` | Medium for EBO only (the config author is trusted, but a mistaken or tampered file could reach internal services such as a cloud metadata address) |
| S-8 | The REST and MQTT adapters import `peer_blocked` from the connector probe runner package (`connectors.runner.service`). The runtime image will need that package, or the function moves to a shared place (a shared-code change). | adapter imports | Low (design and packaging) |
| S-9 | Secret redaction is tested adapter by adapter, but there is no single sweep that plants a canary secret and proves it never appears in logs, status, operator output, state file, exceptions or reprs across every adapter and failure path. Masking relies on known exact values plus text patterns. | `redact_text`, per-adapter tests | Medium (UNVERIFIED as a whole) |
| S-10 | Core delivery requires HTTPS outside loopback and refuses redirects and proxies, but trusts system CAs only (no private CA option) and has no tested key rotation procedure. | `core_sink.py` | Low to Medium |
| S-11 | The Core key and operator token are read once at start (rotation needs a service restart). Environment secrets remain allowed in production mode with only a warning. | `service.py` | Low |
| S-12 | The EBO adapter depends on third-party packages (`requests`, `urllib3`, `zeep`); the rest of the connector code imports only the standard library. No vulnerability scan has been run. | imports | UNVERIFIED (needs a scanner: decision D6) |
| S-13 | Files named in settings (`mapping_path`, `state_path`, `ca_file`) can point anywhere the process can read or write. Error text names entry numbers, not content, which limits disclosure. | adapter settings | Low |

Already in place (CODE or VERIFIED earlier): constant-time token comparison; no secret in `settings`, repr, status or errors (per-adapter tests); secret references mapped safely to files (traversal tests); Core sink refuses redirects, proxies, oversize bodies and non-1.0 batches; MQTT TLS verification on by default; read-only adapter contract tests; bounded request bodies on the operator surface; state file holds only the five approved fields.

## 3. Proposed work items

Items are small and separable. "Runtime-only" items change only the runtime service package, its tests and docs. Items that need adapter or shared-code changes are marked and need their own approval.

### A. Operator surface (S-1, S-2, S-3, S-4)
A1. Transport protection per decision D10: either native TLS (standard library `ssl`, server certificate and key from mounted files, optional client-certificate verification), or a documented requirement to terminate TLS in front. Refuse a non-loopback bind without TLS unless an explicit insecure flag is set (and log it loudly). Runtime-only.
A2. Failed-authentication throttling: a small per-source delay or temporary refusal after repeated failures, bounded memory, no lockout of a valid token holder from another address. Runtime-only.
A3. Connection and request limits: a cap on concurrent connections (bounded worker pool instead of a thread per connection), header size and count limits, a total request-time bound. Runtime-only.
A4. Operator audit log: one structured line per action and per authentication failure (time, action, instance id, outcome, caller address, token identity per D11), written to the service log and never containing secrets. Runtime-only.
A5. Token handling per D11: minimum length and a documented generation method; optional multiple named tokens with roles (read-only status versus control); token rotation without a full restart if cheap. Runtime-only.

### B. Configuration and file integrity (S-5, S-6, S-13)
B1. Startup permission checks (warning or refusal per D13): config, state and secrets directories and files must not be group- or world-writable, and must be owned by the service account. Runtime-only.
B2. Log the configuration digest and the effective security-relevant settings of each instance at start (host class, TLS on or off, cleartext allowed) so tampering is visible in the record (this also serves P7-3). Runtime-only.
B3. Production policy mode (D13): refuse to start an instance whose settings turn off TLS verification or allow cleartext, unless an explicit service-level allowance names the instance. The settings come from the adapters' own option lists, so the check can be generic by setting NAME patterns plus an adapter-declared list; an adapter-declared "weakens security" marker would need an SDK/registry change (separate approval). Runtime-only for a name-pattern first version.
B4. Path confinement (D14): require `mapping_path`, `state_path` and `ca_file` to resolve inside configured directories. Runtime-only (the runtime already sees the settings).
B5. State and lock files: open with no-follow and exclusive-create semantics, check the directory's mode and owner, refuse symlinks. Runtime-only.

### C. Egress (S-7, S-8) per decision D12
C1. Inventory and tests of what each adapter can reach today (a table plus tests that pin current behavior, including the two adapters without a peer check). Tests only.
C2. Runtime-level egress allowlist (optional, default off): a service setting listing the networks or host patterns instances may contact; enforced before an instance is built, from settings the descriptors already name (host, base URL, broker, device address). It cannot see redirects or DNS answers at connection time, so it complements, not replaces, adapter-level peer checks. Runtime-only.
C3. Adapter-level peer check for EBO (same policy as REST and MQTT), and optionally aligning BACnet's inline check with the shared `peer_blocked` policy (BACnet already refuses the dangerous classes; only differences are IPv6 forms, which its IPv4-only transport does not use). Needs adapter changes: **separate approval**, and live-system implications (a legitimate private BMS address must still work, as it does for REST and MQTT today via the non-strict mode). *Corrected 2026-12-14: BACnet was previously listed as having no check.*
C4. Move `peer_blocked` out of the probe runner package into a shared module so the runtime and adapters no longer import the runner. Shared-code change: **separate approval**; alternative is to ship the runner package in the runtime image (P7-5).

### D. Secrets (S-9, S-10, S-11)
D1. Cross-adapter canary sweep test: plant unique canary values as the vendor secret, Core key and operator token; drive every registered adapter's success and failure paths (connection refused, auth failure, malformed replies, timeouts) and assert the canaries appear nowhere in logs, status, operator responses, the state file, exception text or reprs. Tests only; may reveal adapter findings that would then be reported, not silently fixed.
D2. A logging filter at service level that masks the values of resolved secrets in any log record (a second line of defense). Runtime-only.
D3. Core key rotation: document and test the procedure; decide whether a reload without restart is worth building. Optional private CA file for Core (`ca_file`) with hostname verification kept on. Runtime-only (sink option) if approved.
D4. Environment secrets: refuse in production mode per D13 (the service already warns).

### E. Supply chain (S-12)
E1. Dependency inventory with pinned versions for the runtime path (read-only, no install). E2. Vulnerability scan of the EBO adapter's third-party packages and, later, the images (P7-5). Both need a scanner or network access: **decision D6**, not started here.

### F. Review and documentation (all)
F1. A one-page threat model (STRIDE style) for the runtime service, its operator surface and the file and secret boundaries. F2. A findings register (this table, kept current) with severity, owner and status. F3. An independent read-only review by the `security-reviewer` agent of the runtime service, sink, operator surface, state and secret stores, run after A to D so it reviews the hardened code; its findings are reported as given. F4. Operator documentation: required filesystem permissions, token and key provisioning, rotation, network placement, what to monitor.

## 4. Decisions (original proposals; D10 to D14 are now approved, see 4a; D6 to D9 remain pending)

| # | Decision | Options | Recommendation (pending your approval) |
|---|---|---|---|
| D10 (APPROVED, see 4a) | Operator surface transport | (a) native TLS in the service, (b) require a TLS-terminating proxy, (c) plain HTTP on loopback or a private segment only | (a) with an explicit insecure flag for development, because it removes a deployment assumption we cannot check, uses only the standard library, and keeps one fewer component. Mutual TLS optional. (b) is acceptable if your infrastructure already provides it. Never (c) beyond loopback in production. |
| D11 (APPROVED, see 4a) | Operator authentication model | (a) one shared bearer token (today), (b) several named tokens with roles, (c) mutual TLS client certificates | (b): at least read-only versus control, so status access does not imply control, and so the audit log names who acted. (c) can be added with D10 later. |
| D12 (APPROVED, see 4a) | Egress policy | (a) leave per-adapter checks as they are, (b) add the optional runtime allowlist (C2), (c) also add peer checks to EBO and BACnet (C3) and move `peer_blocked` (C4) | (b) now; (c) as a separately approved follow-up, after you confirm legitimate private BMS and device addresses for the lab and pilot. |
| D13 (APPROVED, see 4a) | Production policy mode | which unsafe settings the service refuses in production: env secrets, TLS verification off, cleartext, loose file permissions, plain-HTTP operator bind | Refuse all five by default in a `production` mode, each overridable only by an explicit per-item service setting that is logged. Development mode keeps today's warnings. |
| D14 (APPROVED, see 4a) | Path confinement | confine mapping, state and CA file paths to configured directories, or leave free | Confine, with the directories set by service settings. |

## 4a. Recorded owner decisions D10 to D14

Approved by the owner on 2026-12-14 "as recommended" (the recommendations in the table above). **This records decisions only. It does not authorize P7-2 or any implementation, and it does not approve the proposed first slice.** D6 to D9 remain pending. No change to ingestion contract 1.0, Core, the SDK, the engine or any adapter is approved by these decisions.

### D10 Operator surface transport: APPROVED
- Native TLS in the service, using the standard library (`ssl`); server certificate and key come from mounted files.
- Mutual TLS (client-certificate verification) is optional.
- An explicit insecure flag exists for development only; using it is logged loudly.
- Plain HTTP beyond loopback is never the production configuration. A TLS-terminating proxy (option b) is acceptable only if the owner's infrastructure already provides one; it is not the default.

### D11 Operator authentication model: APPROVED
- Named tokens with roles: at least read-only (status) and control (start, stop, reset, test-connection), so status access does not imply control.
- The audit log names the actor (the token's name), never the token.
- Client-certificate authentication may be added with D10 later; it is not part of this approval.

### D12 Egress policy: APPROVED (the runtime part only)
*(Correction, 2026-12-14: where the approved text below says the EBO and BACnet adapters lack peer checks, only EBO does; BACnet already refuses link-local, unspecified, multicast and broadcast addresses. The approval itself is unchanged: the adapter changes remain separate approvals.)*
- Add the optional runtime egress allowlist (item C2): default off, enforced before an instance is built, complementing (not replacing) adapter-level peer checks.
- NOT approved here, remain separate approvals: peer checks for the EBO and BACnet adapters (C3), and moving `peer_blocked` out of the probe runner package (C4). They wait for the owner to confirm the legitimate private BMS and device addresses for the lab and pilot.

### D13 Production policy mode: APPROVED
- A `production` mode refuses, by default: (1) environment-based secrets, (2) TLS verification turned off, (3) cleartext transport, (4) loose file permissions, (5) a plain-HTTP operator bind beyond loopback.
- Each refusal can be overridden only by an explicit per-item service setting, and every override is logged.
- Development mode keeps today's warnings.

### D14 Path confinement: APPROVED
- `mapping_path`, `state_path` and `ca_file` must resolve inside directories configured by service settings.

### Implementation notes carried forward (not new decisions)
- D10 and D13 interact: in production mode a non-loopback plain-HTTP operator bind is refused (D13 item 5) and the D10 insecure flag is a development tool. Whether a production override of item 5 is allowed, and in what form, is settled when implementation is approved.
- D13 item 3 and item 2 apply through setting names and adapter option lists; an adapter-declared "weakens security" marker would need an SDK/registry change and is a separate approval (see B3).
- The settings that name the allowed directories (D14) and networks (D12) are new service-level settings; their names and defaults are an implementation design point.

## 5. Order and a smaller first slice

Recommended order: C1 and D1 first (they measure, and may reveal more findings), then A1 to A5, B1 to B5, D2 to D4, C2, then F1 and F4, then the independent review F3, then fixes it finds, then F2. C3, C4 and E are separate approvals.
A smaller first slice, if you prefer a reviewable pilot: **C1 + D1 + A1 + A4** (measure the two largest unknowns, protect the transport, and make actions attributable). Everything in it is runtime-only plus tests.

## 6. Acceptance criteria for P7-2 (what "done" must show)

1. The operator surface refuses to serve non-loopback plain HTTP in production mode; TLS (or the approved alternative) is tested with throwaway certificates on loopback.
2. Failed-authentication throttling, connection caps and request limits each have a test that fails without them (mutation-checked, as in earlier packages).
3. Every operator action and every authentication failure produces an audit line without secrets; tested.
4. The cross-adapter canary sweep passes for every registered adapter and failure path, or each gap is a recorded finding with an owner.
5. Production policy checks refuse the approved unsafe settings and are overridable only as decided; tested.
6. State and lock files cannot be redirected through symlinks; tested.
7. The threat model and findings register exist; the independent review ran, and no High finding is open (others are fixed or explicitly accepted by you).
8. Statement of what was not covered: no live system, no penetration test, no image or dependency scan unless D6 is approved.

## 7. Limits and risks

- Everything here is checked on loopback with throwaway material; no claim about a real network, real certificates or a real container follows from it.
- The independent review reads code; it is not a penetration test. A penetration test of the deployed service belongs to production validation (P7-7) and needs your authorization.
- TLS in the service adds certificate lifecycle work (issuance, renewal, rotation) that operations must own.
- Production policy mode can stop an instance that today runs (for example a lab EBO with TLS verification off). Overrides must be per item and visible.
- The egress allowlist cannot stop a hostname that later resolves to a forbidden address unless the adapter checks at connection time (it does for REST and MQTT, not for EBO and BACnet).
- S-5 stays a deployment responsibility even after B1 to B5: file permissions are the real control for who can change configuration. A signed or approval-gated instance configuration would be a design change and is not proposed here.
- No work item changes ingestion contract 1.0 or any vendor-facing behavior; C3 and C4 are the only items that touch adapters or shared code and both need separate approval.
