# Proposals for shared code found during MQTT review (NOT implemented; need owner approval)

All three touch shared code, so none was changed in the MQTT hardening milestone.

## 1. Runtime `health()` is not serialized with scheduled runs
**STATUS: IMPLEMENTED 2026-12-14 (owner-approved, with the three paths: `health()`, `test_connection()` and the scheduled health run).** `connectors/runtime/lifecycle.py` only:
a plain per-instance `Lock` (`_probe`) taken through `Instance._probing()` around exactly those three connector calls; never held with the state `RLock`, never taken by `stop()`, not
covering sync jobs. Wait bound `probe_wait_seconds` (default 30 s, an attribute, not a configuration field). On timeout (assumption chosen by the implementer, owner may change it):
`health()` returns the last known result plus `"stale": true` (or `UNKNOWN`/`BUSY` when there is none) and does not store it; `test_connection()` returns `{"ok": false, "error_code": "BUSY"}`
without storing it; a scheduled run fails with a retryable TIMEOUT (circuit stays closed); `start()` ends STOPPED, not FAILED. Tests: `tests/unit/test_runtime_health_lock.py` (12; 7 failed
before the change and again with the lock disabled). Original proposal text follows.

Fact (read, `connectors/runtime/lifecycle.py`): `health()` calls the connector without the run lock (`claim`/`_busy`), so an operator health call can overlap a poll.
The MQTT adapter now avoids a client-id takeover by using separate `-p`/`-h` ids, but two overlapping health calls, or any other adapter with one connection per
instance, can still collide.
Proposal A (smallest): take a per-instance `health` lock inside `health()` so two health calls never overlap, leaving runs and health concurrent.
Proposal B: an adapter flag in the registration (`concurrent_health: bool`, default true) and, when false, `health()` returns the last stored result while a run is busy.
Recommendation: A, plus a test that two concurrent `health()` calls reach the connector one at a time. Risk: low; a slow adapter makes a second health call wait (bound it with a timeout).

## 2. `engine/units.finite()` raises `OverflowError` for very large ints
**STATUS: IMPLEMENTED 2026-12-14 (owner-approved, this proposal only). Proposals 1 and 3 and F6 are not implemented.** Change: `finite()` returns False when `math.isfinite` raises `OverflowError`; nothing else in shared code changed. Tests: `tests/unit/test_engine_finite_overflow.py` (33; includes a BACnet hostile-device end-to-end case that failed before the fix). BACnet was also affected (a 200-byte unsigned reply), not only MQTT.
Fact (verified): `math.isfinite(10**400)` raises; in the engine this stops a run with an UNCLASSIFIED, non-retryable error and opens the circuit. MQTT now filters such
values itself; any other adapter passing an arbitrary Python int reaches the same failure.
Proposal: in `finite()`, convert inside `try/except OverflowError` and return False (the reading is then dropped and counted as `value_not_numeric`, the existing
behaviour for non-finite values). Add engine and BACnet/EBO regression tests with a 400-digit int. Risk: very low; the golden EBO baseline must still pass unchanged.

## 3. The adapter's `build()` does not receive the instance id
**STATUS: IMPLEMENTED 2026-12-14 (owner-approved, the opt-in flag variant).** `AdapterRegistration.instance_aware: bool = False` (`connectors/runtime/registry.py`, must be a real boolean); when true,
`Instance.initialize` (`lifecycle.py`) calls `build(settings, secrets, instance_id=<id>)`, otherwise exactly as before (REST, EBO, BACnet and the stubs are unchanged and never see the keyword). MQTT opts in:
`derive_client_id(instance_id, host, port, username)` (mapping path no longer part of it), explicit `client_id` still overrides, settings-only validation passes no id. Effect: instances with IDENTICAL
settings now get different ids and do not take each other over; ids are stable across stop/start, reset and a new runtime for the same instance id. Tests: `tests/unit/test_runtime_instance_id.py` (7),
MQTT hardening and flow tests updated/added. Remaining assumption: two SEPARATE runtimes using the same instance id against one broker would still collide (use an explicit `client_id`). Original text follows.

Fact: `AdapterRegistration.build(settings, secrets)` has no instance id, so the MQTT client id is derived from broker, username and mapping path; two instances with
identical values would share it.
Proposal: pass an immutable `InstanceInfo(instance_id)` as a third argument (or a keyword the registry supplies only when the build function accepts it), keeping existing
adapters unchanged. MQTT would then derive the id from the instance id. Alternative with no runtime change: the runtime config validator rejects two MQTT instances with the
same broker, username and mapping (needs cross-instance knowledge the validator lacks). Recommendation: the `InstanceInfo` argument, introduced together with proposal 1 as one small, reviewed runtime change.
