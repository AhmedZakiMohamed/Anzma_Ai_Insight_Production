# EBO EWS connector (phase 1: discovery, read-only)

Vendor: Schneider Electric EcoStruxure Building Operation (v6) through EcoStruxure Web Services (SOAP, HTTP Digest SHA-256). This phase implements the SDK lifecycle (`test_connection`, `health`) and asset/point discovery. It declares only `discovery.assets` in `manifest.json`; it does **not** read values, history or alarms, and never writes or subscribes. Design, decisions and risks: [DESIGN.md](DESIGN.md). It has not been qualified against a real server; see DESIGN section 7.

## Install (separate from Core)

```
pip install -r connectors/ebo_ews/requirements.txt     # zeep, requests; Core and the SDK need neither
```

## Configuration (environment variables)

| Variable | Meaning | Default |
|---|---|---|
| `EBO_BASE_URL` | `https://host[:port]` (no path); HTTPS required outside loopback | required |
| `EBO_USER`, `EBO_PASSWORD` | EBO account (digest); the password is never printed or logged. Use a dedicated least-privilege account (read access to the EWS data only; not an Administrator account) | required |
| `EBO_VERIFY_TLS` | `false` for a self-signed server | `true` |
| `EBO_CA_FILE` | PEM file of the CA that signed the EBO server certificate (verification stays ON; only this CA is trusted). Instance-file setting: `ca_file`. Not allowed with `EBO_VERIFY_TLS=false` | unset (system trust store) |
| `EBO_ROOT_ID` | working root container id (`00/<server name>`); empty = auto-discover (max 3 attempts) | auto |
| `EBO_CONTAINER_BATCH` | container ids per GetContainerItems | `5` |
| `EBO_MAX_NODES` / `EBO_MAX_DEPTH` | walk caps (hitting one makes the result incomplete) | `5000` / `20` |
| `EBO_REQUEST_DELAY` | seconds between requests | `0` |

## Run (operator, against your own server)

```
python -m connectors.ebo_ews discover --dry-run
python -m connectors.ebo_ews discover --out local_out/discovery.json --max-nodes 1000
```

It writes assets and points to the local JSON file (`local_out/` is git-ignored; mode 0600) and prints **only counts** (assets by type, points by data type, incomplete reasons, requests, durations). Exit code 0 = complete, 3 = finished but incomplete, 2 = configuration error, 1 = stopped by an error.

## Safety

Only `GetWebServiceInformation`, `GetContainerItems`, `GetItems`, `GetEnums` can be sent; any other operation is refused in the single function that sends SOAP. The first 401/403 stops all further calls until the connector is rebuilt with new configuration (repeated bad logins lock EBO accounts).

## Tests

`python -m pytest -q tests/unit/test_ebo_ews.py` (no network, synthetic ids only).

## Output format

`discover` now writes an `inventory/1.0` snapshot (see `connectors/sdk/inventory.py`, built in `inventory.py`) with mode 0600. Every incomplete reason, and the error-code and error-relation counts behind a blocked run, are recorded as `blocking_issues`; a run with any of them is `complete=false` and exits 3. A snapshot that breaks a contract rule (for example an id over 128 characters) is not written and the command exits 4. Terminal output stays counts-only.

## Error diagnostics (opt-in)

`discover --diagnose-out PATH` additionally writes every per-id ErrorResult (actual id, code, classifier relation, request ordinal, operation, phase) to a LOCAL file, atomically with mode 0600. It is passive: no extra request, no change to counts, completeness or the inventory snapshot. Ids are never printed; the terminal shows counts only. The file contains real site ids: keep it under `local_out/` (gitignored) and never share it.

## Targeted probes (opt-in, capped)

`probe --diag-in DIAG --list` shows which record indexes belong to which request ordinal and code (no ids, no network). `probe --diag-in DIAG --probe INDEX:id|parent [--probe ...] --probe-out FILE` sends at most 3 single-id `GetContainerItems` requests (one retry only after a TIMEOUT, no paging, abort on authentication failure) for ids taken from the diagnostic file by index. `--dry-run` shows the plan. Results (real ids) go only to the local 0600 file; the terminal shows counts.

The diagnostic file also carries a request ledger (`requests`): one row per request with its ordinal, operation, the requested ids, response counts (items by id prefix, errors by code, errors for requested ids), outcome and seconds. Join it to an error record by `ordinal`. It stores no item ids and nothing from `GetWebServiceInformation`.

`probe --probe ORDINAL@POSITION` (for example `4@1`) selects the requested container at that position of a request listed in the diagnostic file's ledger (first-page `GetContainerItems` rows only; `--list` shows which ordinals carried errors, counts only). It counts toward the same 3-probe cap and follows every other probe rule.

## Site mapping and operational data (T3, offline commands)

```
python -m connectors.ebo_ews mapping-check --mapping local_out/site_mapping.json --inventory local_out/inventory.json
python -m connectors.ebo_ews mapping-gaps  --mapping local_out/site_mapping.json --inventory local_out/inventory.json [--out local_out/gaps.json]
python -m connectors.ebo_ews wsdl-shape --wsdl-file saved.wsdl            # fully offline
python -m connectors.ebo_ews ops-probe --inventory ... --list             # candidate indexes, no ids
python -m connectors.ebo_ews ops-probe --inventory ... --value-index N x5 [--history-index N]   # DRY RUN
```

`mapping-check`/`mapping-gaps` read local files only and print counts and entry numbers, never ids. A redacted example is
`docs/plans/specs/ebo-operational/mappings.example.json`; real mappings stay under the git-ignored `local_out/`.
`ops-probe --execute` sends nothing today (the request shapes are unverified) and needs a separate explicit approval from Ahmed Zaki.

## Offline runner (T4.1)

```
python -m connectors.ebo_ews ops-process --operation GetValues  --response local_out/saved_values.json --mapping local_out/site_mapping.json \
    --origin lab_restored_backup --source-code EBO-LAB --retrieved-at 2026-12-05T11:05:00Z [--requested-id ID ...]          # dry run
python -m connectors.ebo_ews ops-process --operation GetHistory --response local_out/saved_history.json --mapping local_out/site_mapping.json \
    --origin lab_restored_backup --source-code EBO-LAB --retrieved-at 2026-12-05T11:05:00Z --requested-id ID --write --out-dir local_out/run1
```
Local files only: no EBO, no Core. GetAlarmEvents is refused. See DESIGN.md section 11.

### GetHistory by history id (offline)
A GetHistory reply for a `03/` history item names an `11/` ValueItemId. To process it, give the recovery file and its operator-pinned SHA-256, and the
`ops-probe` result file as the response:
`ops-process --operation GetHistory --response local_out/diag/probe_history_N.json --mapping MAPPING --origin ORIGIN --source-code CODE --retrieved-at TIME --requested-id H --history-recovery local_out/diag/history_item_recovery_N.json --recovery-sha256 SHA256`
Only the exact recovered pair is accepted. For recovery format /1 the source identity is the operator's declaration (stated in the evidence). See DESIGN.md section 14.
