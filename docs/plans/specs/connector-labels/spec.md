# Connector labels, Discovery tree, what was found

Status: **APPROVED by Amr 2026-12-22. Steps A and B (stages 1-4) built, 2026-12-23; step C (stages 5-7) built and checked 2026-12-23, not committed; see handover-2026-12-23.md.** Open: non-printable characters in labels (refused today); the test mark follows the data into Discovery (O0, done).

## Goal

A client's systems are read by their connectors. The manager sees **one tree per building**, as **Building -> Floor -> Room (if named) -> System -> Device**, with counts per floor and a list of each system found. No word list in Discovery and no expected list of systems. **Charts** per found system are a second plan.

## Decided by Amr (2026-12-22)

- Several sources in one building are **merged into one tree**, floors matched by the client's numbers. Unmatched items go to Needs placing.
- An engineer may only **pick an existing** floor or room. A source that lists no floors stays unplaced until the source or connector provides them.
- **Systems list now, charts next.**
- **Keep** the "not checked by a person" mark and audit line on safety items.

## What the code does today (checked 2026-12-22)

| Fact | Where |
|---|---|
| A connector sends the vendor type unmodified and names no building, floor or system. This rule is reversed, so three texts change | `docs/INGESTION_CONTRACT.md` 11.2, `docs/CONNECTOR_ARCHITECTURE.md:320`, `connectors/sdk/inventory_v12.py` docstring |
| Discovery guesses kind and safety from a word list | `app/boxes/discovery/impl/classify.py`, `review.py` |
| One-building access and source health both depend on that classification run | `impl/box.py` `single_building_run`, `source_health`; `review.py:45-53` |
| Consumers of proposals and classification: estate, chat, discovery routes and page | `dashboards/impl/estate.py`, `chat/impl/discovery_tool.py`, `app/api/discovery_api.py`, `static/discovery.js` |
| Each source has its own tree and one Core building; there is no merged view | design decision 11 |
| Only five system codes can exist; a floor is a whole number | `db/init/anzma_schema.sql` |
| The reference REST connector reads events only: no inventory endpoint | `connectors/reference_rest/server.py`, `descriptor.json` |
| The runtime always builds `inventory/1.2`; Discovery accepts only `live_customer_site`, and a simulator sends `lab_restored_backup` | `connectors/runtime/discovery.py:153-156`, `discovery/impl/trusted.py:21` |

## Contract change: `inventory/1.3` (additive)

Per entry of `assets`: `role` (required: `building`, `floor`, `room`, `device`, `other`); optional `system` (source's words), `category` (one of the five, only when the connector is sure, never guessed by Core), `safety`, `number` (client's building or floor number), `vendor`. 1.1 and 1.2 stay accepted; the runtime picks the version per connector.

## Rules

1. Discovery copies labels. It does not infer them.
2. **Needs placing:** a room or device with no floor or building above it, a floor with no building, a device with no system, a floor that cannot be matched across sources. Never hidden. A source that lists no building uses the building it is registered to.
3. Merging is per registered building. Floors with the same client number are one floor; names from each source are kept. Rooms merge only on the same name on the same floor.
4. A device with no room sits directly under its floor. `other` nodes (folders) are shown as "Unlabelled", never dropped.
5. An engineer places an item (existing parent, and system). Stored against source and `external_id`, survives rediscovery, audited, wins over the connector. Permission `sources.manage`, with a row in `rbac._POLICIES` and `PERMISSION_COVERAGE.md`.
6. Numbers: the client's; if none, Anzma assigns one once and keeps it (an assigned number never matches across sources). A duplicate client number inside one source goes to Needs placing.
7. Safety: the connector's flag is shown, with "not checked by a person" until an engineer confirms it (same permission). Accepted automatically, audit line kept.
8. One-building callers see a source only if it has exactly one building, counting missing ones. Unknown means hidden.
9. System-restricted callers keep today's refusal (403) until the charts plan.
10. Labels are untrusted text: length limits at receipt, plain-text rendering.

## Stages (new first, old removed last, so nothing breaks in between)

**Grouped into three steps (Amr, 2026-12-22):** A = stages 1-2 (connector), B = stages 3-4 (tree on screen), C = stages 5-7 (chat, removal, checks). Report and approval per step, not per stage.

| Stage | Work | Done when |
|---|---|---|
| 0 | Amr approves; notice to Ahmed (v0.2 section 17 also asks Ahmed to review every external mapping) | Written here |
| 1 | Contract doc, SDK, runtime version choice, Core validator, migration 031 (the snapshot store needs the new columns) | 1.1 and 1.2 unchanged, 1.3 accepted, bad labels refused |
| 2 | Reference REST connector gets an inventory endpoint, fixture, `discover_nodes`, descriptor; two sources for one building, to test merging | A real run sends labels. Needs O1 |
| 3 | Migration: labels on Discovery's raw and tree nodes, one table for placements, numbers and safety confirmations. Tree from labels, merge, labels in change detection, new access and health rules, place and confirm routes | Unlabelled items listed, two sources give one floor, placement survives a second run, one-building tests pass |
| 4 | Estate view and panel: merged tree, counts per floor, systems list, Needs placing, place and confirm | Walked in a browser with no demo data |
| 5 | Chat answers from the same tree | Same counts as the panel |
| 6 | Remove word list, proposals, decision route, review buttons | No classification code left |
| 7 | Security review, count check, database runs, independent verdict | PASS |

Changed recorded answers (discovery and estate goldens) need the owner's OK at stages 3 to 6. Migration 029 tables are kept, no longer written.

## Still open

- **O0.** Done 2026-12-22: the discovery run records `test_data` (migration 032); it is labelled in the tree, estate and chat, hidden with the switch off, and never compared with live data.
- **O1.** Answered 2026-12-22: a test switch, off by default (`ANZMA_DISCOVERY_ACCEPT_TEST_DATA=1`).
- **O2.** The Self-Service Blueprint (sections 5 and 9, gate G2) asks for proposed mappings with confidence and evidence, customer approval, and tag and asset mapping review. This plan drops them; Needs placing covers location only. Accept, or ask the CEO for a waiver.
- **O3.** Phase 1 names EBO as the real BMS (`PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md` section 5). Who builds its labels, and when? EBO cannot be discovered through the runtime today (no `discovery.raw_tree`). Nothing is proven on a real system.
- `category` is proposed. Nothing in these stages uses it; it keeps today's analytics working once charts arrive.

Not covered: charts, dashboard email sign-in, step 4.12, MQTT and database discovery.
