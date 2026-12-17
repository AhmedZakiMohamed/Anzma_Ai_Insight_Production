# Vendor alarm ingestion: design note

Status: **design only, not approved**. Date 2026-12-17. No code changed.
Tags: **[V]** verified in our code/docs (file:line), **[D]** documented by vendor/standard, not tested by us, **[U]** unknown.
Owner decisions applied: read-only toward customer systems; one incident per fault, vendor alarm is linked evidence, never a second count; protocol-agnostic shape. Buffer limits (72 h, drop oldest) are out of scope here.

## 1. What a vendor alarm is, and its canonical shape

A vendor alarm is the source system's own statement that a condition is abnormal. It is evidence, not proof: an alarm is not a fault, *acknowledged* only means a person clicked in the vendor UI, and *return to normal* means the condition ended, not that anyone fixed it.

One alarm **instance** goes through **transitions**. Each transition is one ingest event record.

| Canonical field | Carried in ingest 1.0 as | Notes |
|---|---|---|
| transition id | `source_event_id` | Must be unique **per transition**, e.g. hash(instance key, vendor state, transition time). See risk R1. |
| asset | `asset.external_id` | Resolved by the approved Site Mapping. |
| canonical state | `event_type` (one type per state, below) | Chosen by the approved mapping; unlisted vendor state -> `vendor_alarm_state_unknown`, never guessed. |
| transition time | `observed_at` | Source clock, converted to UTC `Z` by the connector (contract §3). |
| severity | `severity` INFO/WARNING/CRITICAL | From the approved `severity_map`. |
| instance key, first-occurrence time, vendor state, vendor severity/priority, vendor type, message | `details.alarm.{key, occurred_at, vendor_state, vendor_severity, vendor_type, message}` | Kept **verbatim** (strings). |
| retrieval facts | `source_metadata` | As EBO does today (`connectors/ebo_ews/normalize.py:81`). |

Proposed catalogue event types (new rows, migration in DB box):

| `event_type` | `event_class` | Meaning |
|---|---|---|
| `vendor_alarm_active` | FAULT_OPEN (outage_class FAULT) | Condition went abnormal. |
| `vendor_alarm_normal` | FAULT_CLOSE, resolves `vendor_alarm_active` | Returned to normal. |
| `vendor_alarm_acknowledged` | ACTIVITY | Someone acknowledged in the vendor system. |
| `vendor_alarm_cleared` | ACTIVITY | Removed from vendor alarm list. |
| `vendor_alarm_state_unknown` | ACTIVITY | Vendor state not in the mapping; kept, never acts. |

Where an approved mapping says the alarm *is* a known domain event (e.g. `fire_alarm_triggered`), that type may be used instead; `details.alarm` is still sent.

**Can ingest 1.0 carry it?** Yes on the wire **[V]**: event `details` is an opaque object up to 8 KiB (INGESTION_CONTRACT.md §2, §5.2) and natural key is `(source, source_event_id)` (§5.2, l.464). What 1.0 lacks is a *documented, validated* `details.alarm` convention. Recommendation: add it as **MINOR 1.1** (§5.2.1 "Alarm events", validation only for the new event types, so no existing sender changes), written in INGESTION_CONTRACT.md before code. Blocker **[V]**: Core accepts exactly `"1.0"` (`app/boxes/ingestion/impl/batches.py:327`), contrary to §4 ("accepts the current MAJOR"); that must be fixed first.

**R1 (first-write-wins) [V]:** `alarm_event_id` uses EBO's `ID` as `source_event_id` when present (`normalize.py:52-55`). If that ID names the alarm instance (same ID for active, ack and normal), D3 rejects every later transition as `CONFLICT`. Whether EBO's ID is per instance or per transition is **[U]**.

## 2. What each protocol really gives

| Protocol | Available read-only | Status |
|---|---|---|
| EBO EWS `GetAlarmEvents` | `AlarmEvent{ID, SourceID, TimeStampOccurrence, TimeStampTransition, Priority:int, State:int, Type, Message}`; no time or source filter | Field names **[V]** in `wire.py:192`, taken from lab WSDL (reported, DESIGN.md §9). Operation is refused until Ahmed approves a filter and time policy **[V]**. State/Priority/Type vocabularies, which timestamp is event time, and whether ID is per transition **[U]**. |
| EBO `AcknowledgeAlarmEvents`, `Subscribe`, `GetUpdatedAlarmEvents` | none | Forbidden by allowlist **[V]** `client.py:61`. |
| BACnet ReadProperty (polling) | `Status_Flags` IN_ALARM/FAULT (read today **[V]**, `bacnet_ip/connector.py:321`, used only as telemetry quality); `Event_State`, `Acked_Transitions`, `Event_Time_Stamps` | Latter **[D]** (standard), not read by our code. Polling sees *state*, not every transition; short alarms between polls are missed; timestamps may be device-local without zone. |
| BACnet `GetEventInformation` / `GetAlarmSummary` | active alarm list, read service | **[D]**; no encoder exists (`codec.py:3`). |
| BACnet SubscribeCOV / event notifications | push | Creates state in the device or needs a write to the Notification Class recipient list: **outside the read-only rule**, needs a separate approved design. |
| MQTT | broker SUBSCRIBE (reads the broker, writes nothing to devices) | Adapter reads telemetry only and refuses `alarm_sources` **[V]** `mqtt/mapping.py:18`. MQTT defines no alarm payload: per-publisher contract, **[U]**. A transport ack (PUBACK) is not an alarm acknowledgement. |

The mapping engine already has protocol-neutral `alarm_sources` (`transition_map`, `severity_map`) **[V]** `connectors/engine/mapping.py:87`; only EBO uses them.

## 3. Matching vendor alarms to our detections (proposed, needs Ahmed's review)

Today, if a vendor alarm maps to an event our rules consume (`fire_alarm_triggered` -> rule `FIRE_SMOKE`, `alert_engine.py:376`), the detection *is* built from the vendor alarm: no duplicate by construction. Matching is needed when we detect the same fault from telemetry.

**Proposed rule.** A vendor alarm instance becomes one alert with `rule_id = VENDOR_ALARM`, `detection_method = source_reported`, `first_ts` = active time. The existing grouping (`incident_engine.py:72`, same asset or same system type in same location, 15 min gap) puts it in the same incident as our detection, whatever arrives first. Key: `(VENDOR_ALARM, asset_id, first_ts)`, already unique (`alert_rows.py:110`). The incident is counted once; the vendor alert is shown as evidence, and alert-count KPIs exclude `source_reported`.

| Case | Outcome |
|---|---|
| First seen (active) | Source-reported alert; attaches to a linked open incident within 15 min, else opens one. |
| Repeat poll, same transition | Same `source_event_id` -> `DUPLICATE`; alert key unchanged. Nothing new. |
| Re-alarm after normal | New instance, new alert; joins the incident if within 15 min of its last activity (flapping = one incident). |
| Acknowledged in vendor | Event stored, shown as evidence. **Does not** acknowledge our incident. |
| Return to normal / cleared | Event stored, shown as evidence. **Does not** resolve our incident (operator resolves; open question Q2). |
| Unknown state | Stored, never opens or closes anything. |
| Our detection, no vendor alarm | Incident as today. UI says "vendor alarms not collected" when the source lacks alarm capability; never implies the vendor saw nothing. |
| Late/backfill alarm, incident already resolved | Attach to the resolved incident if within window, never reopen; today grouping only sees unresolved incidents, so this needs a change. |

Options for a vendor alarm with **no** matching detection:

| Option | Pro | Con |
|---|---|---|
| A. Evidence-only, no incident | No noise | Real alarms can be missed. |
| **B. Source-reported alert -> incident (recommended)** | Order-independent, replay-safe, reuses grouping | Needs a new `detection_method` value and KPI filter. |
| C. Wait 15 min, then decide | Fewer incidents | Order-dependent; backfill can change the answer. |

Recommendation: **B** for WARNING/CRITICAL, **A** for INFO.

## 4. Box ownership and contract changes

| Box | Owns |
|---|---|
| Connectors | Read, map vendor state/priority, build records. No matching, no incident logic. |
| Ingestion | Validate `details.alarm` for alarm types, store events, D3. |
| Alerts | `VENDOR_ALARM` rule, grouping, incident lifecycle. |
| DB | All SQL: catalogue rows, `detection_method` value, grouping query change. |
| Analytics | Exclude `source_reported` from alert counts. |

Changes, in order: (1) Core accepts any `1.x`; (2) INGESTION_CONTRACT.md §5.2.1 + `1.1`; (3) catalogue migration; (4) per-transition `source_event_id` in connectors; (5) alerts/DB changes. All additive.

## 5. Golden test cases for the implementation step

| ID | Fixture | Expected |
|---|---|---|
| G1 | active, ack, normal of one instance with the same vendor ID | 3 accepted events, 0 `CONFLICT` |
| G2 | same batch replayed; same alarm polled 10 times | duplicates only, one alert |
| G3 | vendor alarm before our telemetry detection, and reverse order | one incident, two alerts, identical result both orders |
| G4 | vendor ack | incident status unchanged |
| G5 | normal | incident still open |
| G6 | unknown vendor state 7 | stored as `vendor_alarm_state_unknown`, no alert |
| G7 | flapping: 5 active/normal cycles 3 min apart | one incident |
| G8 | BACKFILL alarm after incident resolved | attached, not reopened, no new incident |
| G9 | INFO vendor alarm, no detection | evidence only |
| G10 | timestamp with offset or no zone; vendor clock 4 min ahead | rejected `INVALID_TIMESTAMP`; accepted (within 5 min) |
| G11 | DST fall-back hour at a site in local-time vendor | two distinct UTC events |
| G12 | contract `1.0` sender unchanged | still accepted |

## 6. Open questions

Owner:
- Q1. Option B for unmatched WARNING/CRITICAL, A for INFO?
- Q2. Should vendor return-to-normal ever auto-resolve our incident, or always the operator?
- Q3. Keep unknown-state alarms as evidence (recommended) or drop-and-count as EBO does now?
- Q4. Is MQTT broker SUBSCRIBE inside the read-only rule? BACnet COV stays out until a separate design.

Ahmed:
- A1. The matching rule: same asset only, or the full existing grouping (same system type in same location)? Is 15 min right?
- A2. EBO: is `AlarmEvent.ID` per instance or per transition? Which timestamp is event time? State/Priority/Type vocabularies?
- A3. Which vendor alarms map to domain types (`fire_alarm_triggered`, `hvac_fault`) instead of generic ones?
- A4. Alert-count KPIs excluding `source_reported`: agreed?

Not verified: any real EBO, BACnet or MQTT alarm traffic; the lab WSDL itself; live database schema (read from migrations only).

## Owner decisions (Amr, 2026-12-17)

Recorded in chat; these answer owner questions Q1-Q4 above. Questions for Ahmed (A1-A4) are still open.

| # | Decision |
|---|---|
| Q1 | A vendor alarm with no matching detection opens an incident for WARNING and CRITICAL. INFO alarms are kept as evidence only. |
| Q2 | A vendor return-to-normal never resolves our incident automatically. The operator always resolves it. |
| Q3 | Alarms in a state our mapping does not know are kept as evidence (not dropped). |
| Q4 | Subscribing to an MQTT broker counts as read-only (it writes nothing to field devices). BACnet COV and event subscription stay out until a separate design is approved. |

Also decided the same day: the buffer is 72 hours, 1 GiB per runtime instance, drop oldest, every drop counted; the Core back-date default stays 90 days (the contract lines saying "no age cutoff" are to be corrected); inventory with unmapped counts is in scope for all adapters (additive contract change, documented first); the matching rule between vendor alarms and our own detections needs Ahmed's review.
