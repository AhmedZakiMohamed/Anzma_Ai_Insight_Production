# Universal Connector Platform: Phase 0 baseline record

Local record only. Nothing here is committed or staged. Written 2026-12-14 on branch `main`, HEAD `f59818e` (all Universal Connector
work and the T2/T3 EBO work are uncommitted in the working tree, so this record is the only durable pointer to the baseline).

## Environment

- Python 3.11.9 in a throwaway venv (`/private/tmp/claude-501/s/736457855000/scratchpad/venv`, rebuilt from `requirements.txt`,
  `requirements-dev.txt`, `zeep`, `requests`; pytest 9.2.0, zeep 5.0.0, requests 2.34.2, fastapi 0.115.6, pydantic 2.14.4).
  The repo `.venv` has no pytest. A reboot may delete the scratchpad venv; recreate it the same way.
- No PostgreSQL, no Docker daemon, no network beyond loopback. No EBO or Core contact of any kind.

## Commands (run from the repository root)

```
python -m pytest tests/unit tests/contract -q -p no:cacheprovider -rs                       # full offline suite
python -m pytest tests/unit/test_connector_baseline.py -q -p no:cacheprovider               # golden comparison only
python -m pytest $(ls tests/unit/test_ebo_*.py) -q -p no:cacheprovider                      # all EBO unit tests
python -m pytest tests/contract/ingestion tests/unit/test_core_inventory.py \
    tests/unit/test_inventory_snapshot.py tests/unit/test_inventory_snapshot_v11.py -q -p no:cacheprovider
```

## Results

| Point in time | Command | Result | Source |
|---|---|---|---|
| Before any change (Phase 0 start) | full offline suite | 1841 passed, 1 skipped | recorded in the working log of the session, not re-runnable (state has since changed) |
| After Phase 1 + Phase 2 steps 1-2 | full offline suite | 1900 passed, 1 skipped | re-run in the audit |
| After the Phase 0/1 closure work | full offline suite | **1932 passed, 1 skipped, 523 subtests passed** | run when this record was written |

The single skip is `tests/unit/test_simulator.py:202`: "NOT RUN: set explicit disposable staging Core/PG variables to run real-Core
simulator checks". It needs a disposable Core and PostgreSQL and is expected to skip offline.

Not run (guarded, need a disposable PostgreSQL on host port 18000-19999; Docker was not running): everything under
`tests/integration/` that touches the database, notably `test_ebo_core_compat.py` and `test_inventory_snapshots.py`.

## Golden fixture provenance

- Files: `tests/fixtures/connector_baseline/golden.json` and `capture.py`. Both are untracked in Git and unchanged since creation.
- `golden.json` sha256 `84d2e1e62d8806f5bc5da02b6e4538fdce2eb098eaa872fc4f6386bc0f70ff42` (last modified 2026-12-14 17:07:49).
- `capture.py` sha256 `aa0645c4286bcaa686f67c66559dbf0884a308f66491f2a9b9182a8c53d557db`.
- Captured from the connector code BEFORE any engine refactor and before the Phase 1 SDK additions (golden written 17:07; the first
  Phase 1 module is dated 17:09). This ordering is established from file times and the session log, not from version control.
- Content: `ebo` (13 scenarios: current values, history complete/more-data/unit-mismatch/unreported, alarms by occurrence and by
  transition, conversions, mapping digest/approval, refusals, delivery mode, nothing mappable) and `reference_rest`
  (11 scenarios: fetch, `canonical_batch` and its refusals, full-acceptance check, checkpointed sync including a rerun).
  Volatile values (uuid4 batch ids, wall-clock `sent_at`) are replaced by a checked placeholder; every other field is compared exactly.
- Regenerating it is a deliberate act (`python -m tests.fixtures.connector_baseline.capture --write`) and was NOT done.
- Comparison: `tests/unit/test_connector_baseline.py` (determinism, per-key and whole-document equality). Passes.

## Known limits of this baseline

- The golden file is only as durable as the working tree. Committing it is the owner's decision.
- Only offline processing is frozen. Live EBO behaviour and Core database behaviour are not part of this baseline.
