# Decision paper: Modbus timestamp and quality (for the owner; nothing implemented)

Problem. Modbus TCP/RTU registers hold a value only: no source timestamp, no quality. The platform rule (SDK descriptor: an adapter's own clock is not a
valid observation time; engine: no source time, no record; Core ingestion 1.0: `observed_at` is when the source observed the value, quality is GOOD/UNCERTAIN/BAD,
and an omitted quality is stored as GOOD) means a plain Modbus adapter can send nothing today. Constraint for every option: `observed_at` keeps its meaning and
ingestion 1.0 is not changed.

## Options

**A. Source-side timestamp register (honest, no rule change).** Many meters/PLCs expose a clock or "last update" counter in registers (or a gateway adds one). The mapping
declares which registers form the timestamp (e.g. epoch seconds, or Y/M/D/h/m/s words, with a declared zone). The adapter reads value and timestamp in one request block
and passes it as the source time. Quality from a status register via explicit quality rules, as for BACnet. Works only where such registers exist; otherwise no data.
Risk: device clocks drift or are unset; a plausibility window (not in the future, not older than X) is needed; reads should be one atomic block.

**B. Gateway or edge collector that owns time (no rule change in Core).** A separate component (PLC logic, an edge gateway, an MQTT bridge) samples Modbus and publishes
with its own trustworthy timestamp, which then flows through the existing MQTT adapter. Time is "provided by the gateway", declared as such in the mapping evidence.
Cost: a component to deploy and approve; moves the trust to the gateway clock.

**C. Poll-time as a separately labelled value (needs an owner decision, not recommended as `observed_at`).** Record the collector's read time as a different field, never in
`observed_at`. Ingestion 1.0 has no field for it except `source_metadata`, so Core analytics would not see it as the observation time and freshness would be unknown. The
record would still need an `observed_at`, which is the problem. Only viable if a future ingestion contract version adds an explicit "collected_at, source time unknown" semantics.
This changes the Core contract and is outside the current constraints.

**D. Diagnostics only.** Modbus adapter in monitor-only mode (reachability, register read tests) that never delivers telemetry to Core. Safe, low value, can ship early to prove
connectivity.

## Quality representation (all options)
Modbus has no quality. Allowed sources: a status/alarm/validity register (explicit mapping rules); Modbus exception responses (illegal address, device busy) mapped to read
failures, never to values; link health is a connection fact, not a value quality. Never default to GOOD; a point without an explicit quality rule is not sent (existing engine rule).

## Recommendation
A for devices that have a clock, B for those that do not, D first as a safe stepping stone. Do not choose C without a Core contract decision. No SDK, engine or Core change is
needed for A, B or D. Needs from the owner: which option(s), and which real devices/gateways are in scope (clock registers, scaling/endianness, zone, plausibility window).
