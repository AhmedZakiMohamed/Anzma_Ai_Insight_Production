# Guided BMS connections (connection phase only)

Status: implemented locally and **uncommitted**; verified with unit tests and mocks only. **No real building system, EBO server, broker or BACnet device was contacted.**
Scope: create, validate, test, securely save and monitor a connection to a building system. It deliberately contains nothing for Discovery, Classification, Asset registration, Point discovery, Site Mapping, Canonical Metric Mapping or production telemetry; those belong to the Discovery work and are not stubbed here. After a successful test the screen says "Connected successfully — Ready for Discovery integration." and shows a disabled "Discovery: not available yet" marker.

## Flow
Browser → Core (`/api/v1/bms-connections`, `app/api/bms_connections_api.py`, rules in `app/boxes/ingestion/impl/connections.py`, SQL in `app/boxes/db/impl/connection_rows.py`, migration 032) → **connector runtime** operator route `POST /v1/connection-tests` (`connectors/runtime/connection_test.py`) → the same `AdapterRegistration.build(...).test_connection()` the runtime already uses. There is no second connector engine, the browser never reaches a building system, and Core never imports connector code.

## Implemented connectors (profiles)
| Profile | Kind | Auth | Notes |
|---|---|---|---|
| `ebo-ews` | Vendor-specific (Schneider Electric EcoStruxure Building Operation, EWS) | HTTP Digest SHA-256, user + password | Probe `GetWebServiceInformation` (read-only). TLS verified always; private CA by file name. |
| `bacnet-ip` | Protocol only | none | Unicast Who-Is to listed devices. Not a claim of support for any vendor. |
| `mqtt` | Protocol only | user + password | MQTT 3.1.1, TLS by default; cleartext needs an explicit acknowledgement. |

Siemens, Honeywell, Johnson Controls and others are **not** listed: protocol availability is not vendor support.

## Test stages (only what is really tested)
configuration, destination (SSRF policy), dns, tcp, tls (strict verify), authentication, protocol, read_service. `read_authorization` is reported as **not tested**. UDP targets mark tcp/tls not applicable; credential-free protocols mark authentication not applicable. Failures are classified: configuration, policy, network, tls, authentication, authorization, protocol, timeout, unsupported, internal. Vendor error text is never relayed; every message is a fixed sentence with an action hint.

## Overall states
`untested`, `connected`, `connected_with_warnings`, `configuration_invalid`, `connection_failed`, `authentication_failed`, `connection_lost` (a failure after an earlier success).

## Security
- Credentials: AES-256 `pgp_sym_encrypt` in PostgreSQL under `ANZMA_CONNECTOR_ENCRYPTION_KEY` (bound parameter, never stored). Only `connection_secret` decrypts, for one test, in Core memory, sent to the runtime over the operator channel (bearer token; https or loopback only). Never in a response, log line, audit row, test history or error. Response models are an allow-list. If the key is missing, saving a credential is refused (503) rather than stored weakly.
- Permissions (no new permission added): view `sources.view`, test `connectors.test`, create/edit/delete `sources.manage`; building scope enforced, out-of-scope = not found.
- SSRF: the runtime owns the destination policy: `ANZMA_CONNECTOR_ALLOWED_HOSTS` (hosts, IPs or CIDRs; empty refuses everything); loopback, link-local/metadata, unspecified, multicast, reserved and broadcast are refused even when listed; the TCP/TLS stages connect to the checked IP.
- Lock-out protection: after `authentication_failed` no further test runs until the user name or password is changed (a rename does not clear it); a 5 s cooldown after a test (15 s after a failure) is claimed under a row lock; the runtime allows at most 2 concurrent tests and a hard deadline.
- TLS verification cannot be switched off from the UI; `ca_file` is a plain file name resolved under the runtime's CA directory (`ANZMA_RUNTIME_CA_DIR`, default `/etc/anzma-runtime/ca`).

## Deployment prerequisites (not done by this change)
1. Set `ANZMA_CONNECTOR_ENCRYPTION_KEY` (>= 32 chars) for Core.
2. Enable the runtime operator surface for Core: generate certificates with `scripts/make_operator_tls.sh` and set the listed variables, exactly as in `docs/RUNTIME_DEPLOYMENT.md` (section "Operator surface for Core"). Core reaches `https://connector-runtime:18113` over the private `operator` compose network with verified TLS.
3. Set `ANZMA_CONNECTOR_ALLOWED_HOSTS` on the runtime to the customer's building-system hosts.
4. Apply migration 032. Everything above empty = the screen works for configuration and reports typed 503s for tests.

## Not verified (needs a real system)
Core-to-runtime over TLS WAS verified in an isolated Docker network (no building system; every destination refused by the empty allow-list); DNS/TCP/TLS handshakes against real hosts, EBO Digest login and nonce behaviour, MQTT broker TLS/auth, BACnet UDP on a real network, pgcrypto on the production database (the SQL test `tests/integration/test_bms_connections_sql.py` is written but has **not been run**).

## Tests
`tests/unit/test_connection_tester.py` (runtime tester), `tests/unit/test_bms_connections_api.py` (Core: validation, permissions, secret redaction, status, retry guard, runtime call over loopback fake), `tests/integration/test_bms_connections_sql.py` (real PostgreSQL, not yet run), `frontend/scripts/check-connections.ts` (pure UI logic via `npm run check:connections`). React rendering tests need a test runner that is not installed.
