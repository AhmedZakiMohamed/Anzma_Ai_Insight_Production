# Universal Connector Platform: Phase 5 status (second protocol: BACnet/IP)

Local record, nothing staged or committed. Branch `main`, HEAD `f59818e` (2026-12-14). Offline only: loopback UDP to an in-process
simulator and loopback HTTP to a fake Core. No Docker, no database, no real BACnet device or network, no real Core, no live EBO.
The task text was cut off after "Test the complete flow:"; it was read as simulator -> adapter -> runtime -> Core sink -> Core.

## Status

| Item | Status |
|---|---|
| Implementation | **DONE, offline** |
| `tests/unit` + `tests/contract` | **PASSED**: 2123 passed, 1 skipped, 523 subtests (Phase 4: 2025; +98). Skip = `test_simulator.py:202` (needs disposable Core + PostgreSQL) |
| New Phase 5 tests | codec 31, adapter 46, runtime flow 11, contract 11 (BACnet) |
| Golden baseline, all EBO / Reference REST / Phase 4 runtime tests | **PASSED** (the shared-code moves below changed no EBO or REST output) |
| Against a real BACnet device or network | **NOT VERIFIED** (see limitations 1 to 3) |
| Real Core / PostgreSQL ingestion of BACnet telemetry, Docker builds | **NOT RUN** |
| Phase 5 acceptance | **ACCEPTED by the owner on 2026-12-14**, on offline evidence only. Limitations 1 to 9 below stay open (constants unverified against the standard or a real device, no real Core/DB/Docker run) |

## What was built

`connectors/bacnet_ip/` (all BACnet knowledge stays here): `codec.py` (BVLC/NPDU/APDU; the ONLY encoders are Who-Is and ReadProperty, so no
write/command/subscribe message can be built), `constants.py` (object types, properties, units, reliability; the property read allowlist),
`transport.py` (unicast UDP, replies accepted only from the address asked), `client.py` (error taxonomy), `config.py`, `connector.py`,
`mapping.py`, `registration.py`, `manifest.json`, `descriptor.json`, `simulator.py` (deterministic, test/demo only, never imported by the adapter).

- Discovery: unicast Who-Is to each configured address (no broadcast sweep); devices with identity; objects read one object-list entry at a time (no segmentation); per object: type, name, units, description. Unresponsive or duplicate-instance devices mark discovery incomplete.
- Telemetry: present-value of analog, binary and multi-state input/value objects; outputs are discoverable but not read. Real/Unsigned/Enumerated map to numbers; other types pass through and the engine drops them.
- Timestamps: present-value has no sample time, so the device's own clock (Local_Date, Local_Time, UTC_Offset, DST) read just before the values is the source timestamp. No usable clock: no timestamp, the reading is dropped (the local clock is never substituted).
- Quality: status-flags + reliability become a deterministic state token (`normal`, `in_alarm`, `overridden`, `fault+reliability_over_range`, ...). Core quality comes ONLY from the approved Site Mapping's explicit `quality_rules`; no flags = unknown = dropped. The SDK-level `quality` of `read_current` follows a documented adapter rule and is not what Core receives.
- Units: BACnet engineering-unit codes map to the engine's closed source-unit tokens (C, degF, K, %, W, kW); others are reported raw, not guessed.

## Shared code, moved not copied (each guarded by the golden baseline)

| New engine module | Moved from | Result |
|---|---|---|
| `engine/telemetry.py` (`SourceReading`, `normalize_readings`, `add_telemetry`, `NormalizeResult`) | `ebo_ews/normalize.py` | EBO now delegates; BACnet uses it |
| `engine/batch.build_batches` | `ebo_ews/batch.py` | EBO delegates with its own connector id |
| `engine/acceptance.py` (`require_full_acceptance`, `deliver_batches`) | `reference_rest/connector.py` | REST re-exports the same function |

BACnet contains no record builder, envelope, uuid, HTTP client, Core path or evidence copy (a contract test scans for that). Data reaches Core
through the Phase 4 runtime's `HttpCoreSink`, contract 1.0, unchanged.

## Runtime

No BACnet branch in `connectors/runtime/` or `connectors/engine/` (contract test on identifiers and non-docstring strings). The only
runtime file naming it is `builtin.py` (one registration line). **One generic runtime fix** found by the new tests: an instance's `mode`
in `status()` came from whether the adapter supports sync, not whether the instance has a sync job (a monitor-only BACnet instance showed `sync`). It is now per instance (`sync` / `health` / `unknown` before initialisation). Two Phase 4 tests that pinned the registry to two adapters were updated to three.

## Files

New: `connectors/bacnet_ip/*` (12 files), `connectors/engine/telemetry.py`, `connectors/engine/acceptance.py`,
`tests/unit/test_bacnet_{codec,adapter,runtime_flow}.py`, `tests/contract/runtime/test_bacnet_contract.py`, this record.
Edited: `connectors/engine/batch.py` (adds `build_batches`), `connectors/engine/__init__.py` (docstring), `connectors/ebo_ews/normalize.py`
and `batch.py` (delegate), `connectors/reference_rest/connector.py` (acceptance moved), `connectors/runtime/lifecycle.py` (per-instance mode),
`connectors/runtime/builtin.py` (register), `tests/contract/runtime/test_runtime_contract.py`, `tests/unit/test_runtime_registry_config.py`.
Core ingestion 1.0, the SDK, `app/`, migrations, the runner service and every manifest/descriptor other than the new BACnet ones are untouched.

## Limitations and unverified

1. **Protocol constants are from memory, not checked against ASHRAE 135 or a device.** Object-type, property, engineering-unit (62, 63, 64, 98, 29, 47, 48, ...), reliability, error-code and abort-reason numbers, and the BVLC/NPDU/APDU layouts, were written from recall.
2. **The simulator was written by the same author as the codec**, so they agree with each other, which cannot reveal a shared misreading. Real-device interoperability (and the UTC_Offset sign convention: implemented as UTC = local standard time + offset) is unproven. A capture from a real device or an independent stack is needed.
3. **Core ingestion of these records is unproven**: no real Core/PostgreSQL run, no real metric/asset registration. Test mappings are synthetic and written only to temp directories with a digest-matching review block (as the EBO tests do); **no mapping was approved for real use and none was created in the repo**.
4. No inventory snapshot (inventory/1.1) is produced from BACnet discovery; no evidence record equivalent to EBO's retrieval evidence (only counts in the run detail).
5. One ReadProperty per value (no ReadPropertyMultiple, no COV, no trend-log/ReadRange history, no segmentation): slow for large point sets; a device that needs segmentation is refused (classified `UNSUPPORTED_CAPABILITY`).
6. Unicast to configured addresses only: no broadcast Who-Is, no BBMD/foreign-device registration, no routed (other BACnet network) addressing. `UdpTransport` binds `0.0.0.0` on an ephemeral port by default and filters replies by source address; there is no authentication in BACnet/IP itself, so the network path must be trusted.
7. REAL values are IEEE-754 single precision and arrive as such (99.9 reads back as 99.90000152587891).
8. Polling has no checkpoint: each poll sends fresh readings with the device's own timestamps; a poll that fails mid-delivery is not replayed, the next poll reads new values.
9. Docker images do not include `connectors/bacnet_ip` or `connectors/runtime`; nothing was built. `graphify update .` not run.
