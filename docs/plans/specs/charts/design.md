# Charts: turn discovered devices into Core assets

Status: **stages 1-3 committed and pushed (up to b5491b0); stages 4 and 5 done 2026-12-27, not committed.** Results and what is still open are under "Stage 5 results" at the end.

**Scope, decided by Amr 2026-12-23 ("Only the link", as relayed by the hand-over session):** build the asset creation and link, the matching test data, the replay of early events and the preview. The on-screen "not linked" list is **deferred**. No new charts. **Stage 2 waits for Amr's go, and Ahmed needs notice before its code.**

## Why

Charts, alerts and analyses read `assets`, `locations` and `asset_external_ids`. Discovery finds devices but creates none of these. Today only the demo seed and `scripts/state_parity_report.py` create assets and locations; source ids are linked one at a time by script (`scripts/ingestion_admin.py map-asset`, `scripts/provision_runtime_source.py`). A real client install therefore has a building tree and empty charts.

## Approaches

| Approach | Gain | Cost | Verdict |
|---|---|---|---|
| **A. Create assets from the connector's labels** | Existing charts work unchanged | Changes "Discovery only proposes"; mistakes are hard to remove | **Picked (Amr)** |
| B. Engineer links by hand | Nothing wrong gets in | Hundreds of clicks per building | Rejected |
| C. New charts straight from events | No asset writes | A second copy of every chart and rule | Rejected |

## What the code does today (read, not run)

1. **Ids do not match in the test data.** Reference events name `door-north-01`, `door-south-01`, `ahu-03`, `camera-02`, `switch-02` (`connectors/reference_rest/fixture/events.json`). Inventory lists `bms-*` and `acc-*` (`fixture/inventory*.json`). No id is in both, so auto-created assets would show no events. Real EBO: not checked (it sends no labels yet).
2. **An event for an unlinked id is rejected** `ASSET_UNRESOLVED` (`app/boxes/ingestion/impl/batches.py:130-137`) and kept with its full payload in `ingestion_rejections` (same file, about line 428; view `v_unmapped_external_assets`, migration 008).
3. **It does not come back on its own, in one of two ways.**
   - Connectors on the runtime outbox: the batch is reported as delivered, the source cursor moves on, and the rejected batch is set aside, at most 50 files (`connectors/runtime/outbox.py:41, 207-221`, `OutboxSink.submit`). The events are missing until replayed. **Changed 2026-12-26:** a batch refused only as `ASSET_UNRESOLVED` now counts as delivered and is kept only in `ingestion_rejections`.
   - The reference connector keeps its own outbox (`connectors/reference_rest/registration.py:80`). A rejection stops it before the cursor moves, so it resends the **same batch id** each run (`connector.py`, `_run_checkpointed_sync_locked`), and Core answers with the stored old result (`batches.py:365-368`). Its sync **stays stuck even after the asset is linked**, until the connector sends a new batch (`docs/INGESTION_CONTRACT.md:505`). **Changed 2026-12-26:** not for an unlinked-only batch: it moves on. It still resends for any other rejection.
4. **Events must fit the system.** A door event on an HVAC asset is `EVENT_NOT_COMPATIBLE` (`batches.py:204-212`). Events older than the source's back-date limit (90 days by default) are refused (`batches.py:84-90`).
5. **Table rules** (`db/init/anzma_schema.sql:9-30`): `assets.asset_code` is unique across the whole install; `asset_type`, `system_type_id` and `location_id` are required; `locations` is unique on (building_id, name) and `floor` is a whole number; only `HVAC`, `NETWORKING`, `ACCESS_CONTROL`, `CCTV`, `FIRE_ALARM` exist. A link must point to an asset in the source's building (migration 006).
6. **Links are permanent.** `asset_external_ids` refuses UPDATE and DELETE (`db/migrations/015_identity_lock.sql`).

## Who writes

The **Ingestion box** writes. It already owns asset identity mapping (`app/boxes/ingestion/types.py`; `docs/BLACK_BOX_ARCHITECTURE.md` boxes table: asset/person mapping code is Ahmed's). Discovery may not import it, so the Container passes a small port to Discovery, as it already does for the inventory store: `sync_assets(source_code, devices)`.

- Discovery decides **which** devices qualify (it has the labels, tree and placements).
- Ingestion does the writes, in one transaction, with one audit row.

This ends the earlier rule "no route creates or changes a Core row" (`discovery-box-design.md`, "Slice 4 routes", decision 11). Connectors still never write Core tables.

**Ahmed needs notice before any code:** asset identity, `assets` / `locations`, a migration, and his review of every external mapping (v0.2 section 17 table).

## What is created, and when

**When:** after a successful discovery run, and after an engineer's placement. Safe to repeat. A failure never fails discovery; the next run tries again.

**A device is linked when all of these hold:** role `device`; currently listed; the connector gave a `category`; it sits on a floor whose **client** number is a whole number; its source is allowed to create (see Test data).

| Row | Value |
|---|---|
| `locations` | name `B<building> / F<floor> / <room>` (parts left out when absent), floor = the client's number; reused by name, rooms ignoring case. Limit: see decision 8 |
| `assets.asset_code` | `D<source_id>-<16 hex of a hash of external_id>`: stable, never built from the name |
| `assets.name` | the source's name, else the external id |
| `assets.asset_type` | the source's own type text |
| `assets.system_type_id` | from `category`. Never guessed from a name, type or system text |
| `asset_external_ids` | (source, external_id) with a new column `origin = 'discovery'` (hand-made rows stay `'manual'`) |

Safety devices are created like the others (Amr, 2026-12-21: safety items are auto-confirmed for every client, with an audit line and a "not checked by a person" mark). The mark stays in the estate panel; charts, alerts and chat do not carry it (decision 4).

The Core building is the source's registered building. No building is ever created.

## What is not linked, and why

The preview script lists each device with its reason, and a count. The same list on screen (estate panel) is deferred.

| Reason shown | Cause |
|---|---|
| "No category from the source" | `category` is optional |
| "No floor" / "Floor has no whole number" | under Needs placing, or a floor like "G" or a number Anzma assigned |
| "Location name already used" | a hand-made location with that name has another floor |
| "Unlabelled source" | connector sends no labels (every current connector except the reference one) |
| "Test data" | see below |
| "Building has no number, or the source lists several" | the device belongs to, or shares a floor with, a source that lists two or more buildings, numbered or not (`building_not_numbered`; decision 10) |
| "Negative floor" | floors below 0 are not linked (decision 9) |
| "Equipment code already exists" | the external id equals an `asset_code` already in the building (equipment fed by code has no link row). Only the sync checks this, not the preview's qualify rule (`asset_code_exists`; decision 9) |
| "Listing incomplete" | the source's newest run did not list everything (`listing_incomplete`; decision 11) |
| "Invalid input" | a text field too long or with unprintable characters, including right-to-left marks, zero-width characters and non-breaking spaces (`invalid_input`; decision 9) |

While any test link exists, live creation is also refused in that database, for good (links are permanent; decision 9).

## Changes after the first time

Only rows with `origin = 'discovery'` are ever updated.

| Case | What happens |
|---|---|
| Already linked by hand | Left completely alone |
| Renamed | Asset name updated |
| Moved, or re-placed by an engineer | `location_id` updated. Past events show the new place |
| Category changed | **Not** changed (past events belong to the old system); listed for an engineer |
| Missing from the source | Asset and history kept; it shows "no data" or "unknown". Never deleted |
| Source gives it a new id | A new asset; the old one stays |
| Same physical device in two sources | **Two assets**, counted twice. No matching by name |
| Test data | Never creates anything while any live discovery run exists. See decision 1 |

**Audit:** one `connector_setup_audit` row per sync that changed something (source, counts of created / renamed / moved), in the same transaction. The test compares counts with rows. Its `actor_user_id` column is an old UUID type, so a placing user's id goes in `details`. No screen shows this table today.

**Undo:** limited, because links are permanent (fact 6) and events keep their asset. So:
- a per-install switch `ANZMA_DISCOVERY_CREATE_ASSETS`; **off by default**, turned on after the preview has been read; turning it off stops new writes;
- a preview script that lists what would be created and why others would not, before the switch is turned on;
- removing or hiding wrong assets is **not** in this plan.

## Which charts then show values

| Feature | After linking |
|---|---|
| Monitored assets, asset list, counts per system and building | Asset list and filters at once. KPI numbers only **after the first accepted event or reading** (`dashboard_core.py:325`) |
| Alerts raised, critical events, alert rate, alerts and incidents, camera state | Yes, when event ids match (fact 1) |
| Offline frequency | Only from `camera_offline`/`online` and `link_down`/`up` (migration 014), not from generic `offline_start`/`end`. Also needs the building time zone |
| After-hours doors | Needs the building time zone (default start 20:00) |
| Temperature, packet loss and other metric charts | **No.** Needs readings; the labelled reference connector lists no points and sends none |
| Maintenance candidates | No change: locked until the formula is approved (Phase 1 clarification R3-4) |
| Healthy assets % | **0% for a source that sends only events.** An asset with no readings or heartbeats is never "normal" (`dashboard_core.py`, `_asset_status_rows`). Decision 6 |

`create_building.py` sets no time zone: set it with `scripts/freshness_admin.py set-building-schedule`.

## Stages

| # | Work | Done when |
|---|---|---|
| 1 | Test data whose ids match: all five event ids, with categories, in **one** reference inventory file (both sources serve the same events); a longer `lookback_seconds` (default 1 day, events are dated 2-4 Nov 2026 and pass the 90-day limit at the end of Jan 2027) | One real run shows the same id in inventory and events |
| 2 | Migration 034 (`origin`), `sync_assets` in Ingestion, one pure "who qualifies" rule in Discovery (used by the sync and the preview); update `INGESTION_CONTRACT.md` lines 505 and 979 ("no auto-create") | Unit and contract tests below pass |
| 3 | Call it after discovery and placement; switch; preview script ("not linked" list on screen: deferred) | A throwaway install goes from empty to assets; a second run changes nothing |
| 4 | Replay `ASSET_UNRESOLVED` records (events, readings, states) for newly linked ids through the normal checks, inside Core, in a new batch for the same source, with age measured from the first receipt. | Records sent first appear once; replaying twice adds nothing; a replayed record that fails for another reason (unit, metric, time) is recorded and shown, not dropped |
| 5 | Security review, chart walk in a browser, database run, independent verdict | PASS |

**Tests:** each "not linked" reason; repeat run is a no-op; rename, move, category change, missing, new id; hand-made link untouched; two sources give two assets; test data refused when a live run exists; switch off writes nothing; audit counts equal rows; replay is idempotent; one-building users see no new data through the sync.

**Security to check in stage 5:** asset names become source text. Today they reach dashboard HTML (`app/dashboard/static/dashboard.html`) and chat answer text (`app/boxes/chat/impl/answers.py:99, 152`). Discovery's rule was "vendor text never in answer text or prompts": confirm escaping and prompt handling before real client names flow in.

## CEO sources checked

- **Conflict:** both Self-Service Blueprints say "require customer approval for ambiguous or safety-relevant mappings", and gate G2 says "review and save mapping". This design has no approval step. See decision 4.
- v0.2 section 17 has Ahmed review every external mapping. Automatic creation changes how that review can happen.
- **Conflict:** `INGESTION_CONTRACT.md` says Core does not auto-create assets (lines 505, 979). This design changes that; Ahmed needs to know.
- Phase 1 clarifications (2026-12-08) R2-1: discovery, mapping and KPI selection are in Phase 1.
- Kept: connectors never write Core tables (v0.2 section 3); nothing is inferred; no control actions.

## Decided by Amr, 2026-12-23

He accepted all the recommendations ("I accept all of your notes"), as relayed by the hand-over session.

1. **Test data may create assets** only with the test switch on and no live discovery run anywhere. Without this, charts cannot be tried with the reference connector. Test assets stay in that database for good, so use a throwaway one.
2. **A device with no category stays unlinked.** Picking a category per system name may come later.
3. **Floors like "G" or "B1", or unnumbered, stay unlinked.**
4. **No approval step, safety devices included.** The "not checked by a person" mark stays in the estate panel only. This goes against the Blueprint, so **a written waiver from the CEO is needed before a client install** (action for Amr, **not sent**).
5. **Wrong assets cannot be deleted; accepted.** A preview comes first, and the switch `ANZMA_DISCOVERY_CREATE_ASSETS` stays **off until someone has read the preview**. Making chart queries respect `assets.lifecycle_status = 'RETIRED'` is not in this plan.
6. **Keep the health rule.** A source that sends only events shows 0% healthy; ask connectors to send the existing `heartbeat` event.
7. **One device in two sources is counted twice; accepted and said on screen** (the screen note waits with the deferred list). Linking both to one asset is only possible by hand **before** the first sync.
8. **Server-room rules do not apply to discovered rooms; a known limit for this plan.** Alerts and maintenance screening look for a location named exactly `Server Room` (`alert_engine.py:193, 362`, `maintenance_candidates.py:210-230`), so `B12 / F3 / Server Room` gets normal HVAC limits. Devices with no room also share one floor location, so incident grouping may link unrelated ones. A room kind from the connector may come later. Nothing is guessed from names.
9. **Keep the safer choice on four points found in the stage 2 review** ("Keep safer choices"): equipment already sending events by its `asset_code` is not created again; floors below 0 are not linked; one test link blocks live creation in that database; names with right-to-left marks, zero-width characters or non-breaking spaces are refused. Each can be loosened later; a created link cannot be undone.
10. **Keep the safer choice for a source that lists more than one building** ("Keep the safer choice for the multi-building source"): nothing from it, or sharing a floor with it, is linked. A source belongs to one building for access, so its other buildings would be visible to that building's users. Cost: such sites stay unlinked, and if such a source later touches an already linked floor, those assets stay but are no longer renamed or moved. It can be loosened later.

## Stage 5 results (2026-12-27)

- **Chart walk on a clean install** (no demo seed, reference connector, building-only user): 9 assets, 11 early events replayed exactly once, a second discovery added nothing; chart numbers matched the database except one event left out at the end of a time window ("Events by system").
- **Stage 4 adds migration 035** (`ingestion_rejection_replays`); Ahmed needs to know, with 034.
- **Open, needs Amr:** replayed past events raise open alerts carrying old times; chat answers contain device names (an exception to "vendor text never in answer text"); a source whose first listing shows only one of its two buildings could have that building linked for good. (Event `details` and names no longer reach the AI explanation: fixed in d28985c.)
- **Seen on the walk, outside this plan (not checked whether older):** a building-only user gets 403 in chat and on live alerts and errors on first open; "What alerts are open for camera 02?" answered about offline cameras; one camera outage raises two alerts; inviting a user without mail settings returns 503 but leaves the account.
- **Not tested:** the changed end-to-end test (not approved), the AI model, real EBO data.

## Decided by Amr, 2026-12-27

- **Old alerts:** alerts raised by replayed past events are kept ("Keep the alerts").
- **Chat names:** device names in chat answers are allowed, an exception to "vendor text never in answer text" ("Allow names").
- **11. Incomplete listings** ("Skip incomplete lists"): equipment is created or updated from a source only when its newest run is complete. A source that always lists incompletely stays unlinked. **This does not close the two-building risk:** a connector whose account cannot see a building still reports a complete list, and another source sharing a floor with the incomplete one is still linked. Before the switch is turned on, someone must check in the preview that every building the source serves is listed.
