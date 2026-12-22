# Step B design (stages 3 and 4). Implements spec.md rules 1-10; where this file and spec.md differ, spec.md wins.

## Storage (migration 033, records itself in schema_migrations like 031)
- `discovery_raw_nodes.labels jsonb NULL`, `discovery_tree_nodes.labels jsonb NULL` (NULL = unlabelled; keys role, system, category, safety, number, vendor).
- One table `discovery_item_settings`, key (source_id, test_data, external_id): parent_source_id, parent_external_id, system, placed_by, placed_at,
  safety_confirmed_by, safety_confirmed_at, assigned_number. Update in place; every change also writes a discovery_audit line (run_id = newest visible run).
- Test and live data never share a row (`test_data` is in the key).

## Behaviour
- `adapter.nodes_from_inventory` copies labels; `db_api.inventory_nodes` selects the six columns of migration 031. A row with no role = unlabelled.
  Labels are part of change detection; a carried "missing" node keeps its labels.
- A building or floor with no client number gets an Anzma number once (per source, next free, stored in assigned_number). A duplicate client number
  inside one source (two buildings, or two floors of one building) sends those items to Needs placing.
- One-building rule (`single_building_run`): newest visible run's id when EVERY node is labelled and at most one node (missing ones counted) has role
  building; else None. No classification involved. Unlabelled source = unknown = hidden.
- `source_health`: healthy = status ok AND newest run complete. The classification condition is dropped (the field stays until stage 6).
- Classification code stays and keeps working until stage 6.

## Merged tree (pure function, new `discovery/impl/site.py`; box method `site_tree(source_codes)`; the caller scopes the sources, all in ONE Core building)
- Building -> Floor -> Room (only if named) -> System -> Device. A device without a room sits under its floor. Folders (`other`) are listed as "unlabelled", never dropped;
  their children are attached by their nearest labelled ancestor.
- Buildings merge on equal client number. A source that lists no building, or one unnumbered building, belongs to the registered building: its items join the
  only numbered building when there is exactly one, else a building without a client number. Assigned numbers never merge across sources.
- Floors merge on equal client number within a building; rooms on the same name (case and outer spaces ignored) on the same floor. Every source's names are kept.
- Needs placing: room/device with no floor above it, floor with no building it can be given to, device with no system, floor with no client number when
  more than one source lists floors in that building. Never hidden.
- An engineer's placement wins over the connector: parent = an existing floor or room node (any source of the same building), and/or system = a system
  text already present in that building. Missing items are listed with status missing and are not counted.
- Result: buildings (with floors, rooms, systems, devices), counts per floor (rooms, devices per system), systems list (name, device count, vendors),
  needs_placing, unlabelled. Each item carries source_code, external_id, safety, safety_confirmed.

## Routes
- `GET /api/v1/estate/tree?building=<code>` (permission `equipment.view`, same scope rules as the node list; a source hidden from a one-building
  caller is not merged and nothing says it exists).
- `POST /api/v1/discovery/{source}/placements` {external_id, parent_source?, parent_external_id?, system?} and
  `POST /api/v1/discovery/{source}/safety-confirmations` {external_id}: permission `sources.manage`, row in `rbac._POLICIES` and PERMISSION_COVERAGE.md,
  one-building rule applied to the source AND the parent's source. 404 unknown item, 409 parent not a floor/room of this building, 422 nothing to change.
- Names, systems and vendors are untrusted text: plain-text rendering only; vendor `path` never returned.

## Screen (stage 4, app/dashboard/static/estate.*)
Per building: the tree with counts per floor, a systems list, a Needs placing list; place (pick existing floor/room and system) and confirm-safety
controls only for users with `sources.manage`; "Test data" label when any merged run is test data; no demo data.

## Stop and ask the owner
If any recorded golden answer changes, do NOT re-record it: report which and why.
