# EBO integration and protocol-agnostic connector: work order (PARKED, not started)

Date: 2026-12-15 | Owner: Amr Eldesouky | Status: PARKED by the owner on 2026-12-15 ("save it until we are thinking to anything new"). Nothing is built. Resume only when the owner says so.

## Goal
Read live data from a customer's EBO (Schneider EcoStruxure Building Operation) and later from other systems (Siemens and others, other protocols) into the platform. Our own analytics and alert engine detect faults and create alerts and incidents; the connector only delivers clean readings (and, optionally, EBO's own alarms, de-duplicated so one fault never opens two incidents).

## Owner decisions that shape this plan (2026-12-14/15)
- The Smart Connector is NOT a must. Any easier solution is welcome. The CEO's idea was a middleware for EBO now and other vendors and protocols later.
- Old docs and old version names are not authoritative; design from the goal and the real code.
- The connector must be able to meet any protocol: every protocol gets a driver behind one stable interface (no connector understands a protocol by magic).

## Current state (verified by reading origin/main 21f29aa on 2026-12-15)
- connectors/sdk/contracts.py: capability protocols for connection test, health, asset/point discovery, event history, telemetry history, current state, event subscription; standard records (CanonicalEvent, TelemetryReading, StateObservation, ExternalAsset, ExternalPoint); manifest.
- Only one driver: connectors/reference_rest (event history poll; its canonical_batch builds event records only, delivery_mode BACKFILL).
- Ingest already accepts telemetry (metric_code, value, unit, quality), event and state records (app/boxes/ingestion/impl/batches.py).
- connectors/runner/service.py looks like a connection-check HTTP server that imports only the reference connector (structure read, not every line). No scheduler, checkpoint loop, outbox or driver loader exists. The runner Docker image has never been built (G-177).
- app/api/connector_management_api.py exists but is not mounted (decision O3).

## Design: Driver, Mapper, Emitter, run by a Supervisor
- Driver: one protocol, read-only (no write method, so a customer's building cannot be changed through us).
- Mapper: source point to our standard point (device, metric, unit, location); unmapped points are reported, never silently dropped.
- Emitter: standard batches to ingest, retry, outbox for outages, replay.
- Supervisor: runs configured sources (poll or subscribe), checkpoints, backoff.

## Phases
| # | Phase | Who | Done when |
|---|---|---|---|
| 0 | Decisions and inputs | owner | items below answered |
| 1 | Supervisor, plug-in driver loader, live-subscription capability | software-engineer, connector-engineer | a simulated driver runs end to end |
| 2 | Mapper, telemetry and state record builders | connector-engineer, iot-engineer | golden fixtures pass; unmapped points reported |
| 3 | First drivers: EBO web services (EWS), then MQTT | connector-engineer | a shared driver test pack passes with a simulated device |
| 4 | Live proof at the Opera, read-only, 48 hours | owner with the team | values match EBO; fault change reaches an alert; delay measured |
| 5 | Quality: security review, outage and replay tests, independent QA | security-reviewer, qa-gatekeeper | PASS with evidence |
| 6 | More protocols (BACnet, OPC UA, Modbus, Siemens) | connector-engineer | each is one new driver plus a mapping file, no framework change |

## Phase 0: what the owner has to do
1. Decide where the connector runs (recommended: on the customer site, outbound-only connections to our ingest).
2. Decide the first protocols (recommended: EBO web services and MQTT).
3. Decide build vs reuse for drivers (recommended: reuse libraries such as Apache PLC4X or Telegraf for BACnet, OPC UA, Modbus; this is the architect's own knowledge, not checked).
4. Get from Schneider: the EWS specification (Exchange Download Center), Smart Connector developer documentation and licence terms, EBO MQTT help.
5. Get from the Opera (New Capital): a read-only EBO account, the EBO version and licences, the point and alarm list including fire and energy.
6. Customer agreement on personnel/privacy data.
7. Cheap spike before any code: (A) read ten points and live alarms through EWS; (B) see what the EBO MQTT push really sends.

## Reported by web sources, NOT tested (verify in phase 4 or from the EWS spec)
- Smart Connector (Schneider FAQ https://www.se.com/ae/en/faqs/FA378203/): a framework that runs outside the EBO server and exchanges data with EBO through EWS; it does not read field devices (EBO does). Runtime 2.4 developer version free for 90 days on a development machine; deployment part number SXWSWSCDL100001.
- EWS needs a Web Services licence; alarms via GetUpdatedAlarmEvents; forum posts say bulk trend-log retrieval is not allowed and recommend subscriptions over polling and reusing the client session.
- EBO can publish to an MQTT broker, V3.2 or higher, on an interval or on events (https://www.se.com/ae/en/faqs/FA371613/). Whether alarms travel this way is unknown.
- Not found: an official limits list for the Smart Connector or EWS; whether the Smart Connector exposes alarms.

## Not decided / risks
- Unconfirmed claim by an electrical engineer that the Smart Connector does not work for some data ("fire consumption"); the owner did not clarify. Data absent from EBO cannot be read through any connector.
- De-duplication of EBO alarms against our own detected incidents.
- Customer IT may require the Schneider-supported route.
