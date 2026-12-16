# T3 bounded live-probe plan — AWAITING SEPARATE APPROVAL

Status: NOT APPROVED, NOT RUN. No request has been made to EBO. Execution requires your explicit "run the probe" and confirmation of the open items in section 9.
Purpose: learn the real request/response shapes, timestamp/quality/alarm vocabulary of `GetValues`, `GetHistory`, `GetAlarmEvents` so fixtures and mapping rules can be written from evidence. It is not an ingest run: nothing is sent to Core.

## 1. Prerequisite code (needs your approval to write; none exists yet)
A probe-only mode in `connectors/ebo_ews` (modelled on the existing `probe.py`: hard caps in code, ids chosen by ordinal from a local file, results to a local 0600 file, counts only on the terminal). It enables exactly the three operations for the probe command only; the default allowlist stays four operations. The code is written and unit-tested against synthetic fakes first. Request structures are built from the WSDL (never guessed); if the WSDL is not available the probe stops at step 0.

## 2. Operations and request budget

| # | Operation | Kind | Count | Notes |
|---|---|---|---|---|
| 0 | WSDL fetch `GET <endpoint>?wsdl` | HTTP GET, not SOAP | 1 (skip if you give me the saved WSDL — preferred) | gives exact shapes for the three operations |
| 1 | `GetValues` | SOAP read | 1 request, **5 ids** | no paging follow-up |
| 2 | `GetHistory` | SOAP read | 1 request, **1 id**, window **1 hour ending now−5 min**, row cap as the WSDL allows (target <= 100 rows) | no paging follow-up |
| 3 | `GetAlarmEvents` | SOAP read | 1 request, window **last 24 h**, row cap as the WSDL allows (target <= 100) | no paging follow-up |

Hard maximum: **3 SOAP operations + at most 1 retry each (TIMEOUT only) = 6 SOAP requests, plus 1 optional WSDL GET = 7 HTTP exchanges** (each digest request involves the normal 401 challenge handshake). Sequential, never concurrent. `MoreDataAvailable=true` is recorded (flag and presence of a reference) and **not followed**.

## 3. Parameters and scope
- Server: the lab EBO already used for discovery (host not written here). Credentials from the environment (`EBO_USER`, `EBO_PASSWORD`), never typed in chat, never printed.
- Ids come from `local_out/discovery.json` by ordinal, you approve the ordinals (no names or ids shown):
  - GetValues: 5 value items spanning float, integer and boolean (at least one with a unit) taken from **different assets that listed without error**; none under the 68 subordinate-server entries that TIMEOUT.
  - GetHistory: 1 history item only if discovery recorded a usable `03/` item; discovery saw just 1 history item and 24 `INVALID_REFERENCE` history children, so this probe may legitimately return `INVALID_REFERENCE`, which is itself a finding.
  - GetAlarmEvents: scope as narrow as the WSDL allows (single alarm source if a filter exists; otherwise the narrowest time window).
- Read-only: `SetValues`, `ForceValues`, `Acknowledge*`, `Subscribe` family are refused by the allowlist before transport.

## 4. Timeout and retry
Per request timeout 30 s (the discovery setting; EBO outliers reach ~20 s). One retry after a `TIMEOUT` (per-id or transport), 5 s pause, per operation. No retry on authentication failure (circuit breaker trips on the first 401/403 and the run aborts). No retry on schema errors or SOAP faults. 0 s extra load: no loops.

## 5. Expected response fields (to be confirmed against the WSDL, recorded as presence/shape only)
- GetValues: per item id, value, value type, state/quality token(s), priority, timestamp (presence?), units?
- GetHistory: per row timestamp, value, state/quality; `MoreDataAvailable`/`MoreDataRef`; time zone/format of timestamps.
- GetAlarmEvents: event id (stable?), source id, state/transition (raised/cleared/acknowledged), priority/severity vocabulary, timestamps, text, `MoreDataAvailable`.
- Per-id `ErrorResults` codes. Anything not in this list is noted as an unexpected field name only.

## 6. Sensitive-data handling
- Raw responses contain real ids, names, values and alarm text: written only to `local_out/diag/probe_ops_<n>.json` (gitignored, verified `git check-ignore local_out`), mode 0600, atomic write. Not committed, not pasted in chat, not sent to Claude-mem.
- Terminal and my report: counts, field names, type names, token vocabularies reduced to a salted-hash or `<tokenN>` form, timestamp *format and offset* only, never ids, names, values, alarm text or host.
- Fixture creation from probe output uses a redaction step that replaces ids/names/values with synthetic ones and is reviewed before anything enters `tests/fixtures/`.
- Reading values from a live building is operationally sensitive; I will not summarize actual measurements.

## 7. Risks
| Risk | Mitigation |
|---|---|
| Load on EBO / subordinate servers timing out | 6 requests max, sequential, ids chosen away from the TIMEOUT cluster, no paging |
| Account lockout from bad credentials | breaker: one failed attempt, then stop; credentials checked with a local dry run of config only |
| `GetAlarmEvents` window large on a busy system | 24 h window, row cap, no follow-up; if no cap parameter exists, narrow to 1 h |
| A "read" operation with side effects (e.g. EBO treats subscriptions or acknowledgements as state) | only the three listed operations; WSDL reviewed first for any ack/subscription parameter; stop if present |
| Shape surprises | request builder refuses to guess and stops; no ad-hoc retries with different shapes |
| Real data leaking | section 6 |

## 8. Stop conditions (abort immediately, report)
Any 401/403; any HTTP 5xx or SOAP fault on the first attempt of an operation; second TIMEOUT on any operation; response larger than 2 MiB; request builder cannot fill a parameter from the WSDL; WSDL reveals the operation needs a write-capable parameter; request count reaches 7; any output that would contain an id on the terminal; you say stop.

## 9. Open items before you approve
1. Saved WSDL file path (avoids request 0) or permission for the single GET.
2. Approve the prerequisite probe code (section 1).
3. Approve ordinals for the 5 value ids and the history id (I will present ordinals with type/unit class only).
4. Confirm the target is the lab server (not a live building) and that lab data stays a lab origin.
5. Confirm a time window when the lab is in a state you are comfortable probing.

Nothing runs until you reply with explicit approval of this plan.
