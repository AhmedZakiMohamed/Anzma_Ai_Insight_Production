# Discovery classification rules (slice 3, step 3.1)

**Removed 2026-12-23:** the word list, proposals and review step no longer exist (see `../connector-labels/spec.md`, stage 6). History only.

Date: 2026-12-20 (rules corrected after the fixtures found limits L3-L7; the table is regenerated from `RULES` in the code). Source of truth: `app/boxes/discovery/impl/classify.py` and `impl/matching.py` (this table was printed from the code, not written from memory). Fixtures: `tests/fixtures/discovery/`, test `tests/unit/test_discovery_fixtures.py`. Labels: **[verified]** read in the code or proved by a test; **[spec]** owner decision in `discovery-box-design.md`; **[assumed]** not checked against a real site or vendor.

## Kinds [spec, decision 9]
`building`, `floor`, `zone` (room), `equipment`, `point`, `source` (the client's source system), `folder`, `unknown`.

## Rule table [verified]
Text is lower-cased and every run of non `a-z0-9` characters becomes one space (`AHU_01` = `ahu 01`; non-Latin letters are removed). Patterns match whole words. Rules are tried top to bottom; **the first match wins**. Order: type rules (1-6), then name rules; `folder.type` is last, so a container typed `folder` still takes the kind its name says (a building, floor or zone), and stays a `folder` only when nothing else matches. Signal: `type` = vendor type; `root type` = vendor type of a node with no parent; `name` = node name; `leaf name` = name of a node with no children.

| # | id | signal | words (regex) | kind | confidence | state alone | fixture example |
|---|---|---|---|---|---|---|---|
| 1 | building.type | type | `building, site, campus` | building | 0.95 | auto | single_building `b1` |
| 2 | floor.type | type | `floor, level, storey` | floor | 0.95 | auto | single_building `f1` |
| 3 | zone.type | type | `room, zone, space, area` | zone | 0.95 | auto | single_building `z1` |
| 4 | equipment.type | type | `(?:ahu, fcu, vav, crac, crah, pdu, ups)\d*, chillers?, boilers?, pumps?, meters?, panels?, generators?, fans?, compressors?, cooling towers?, transformers?, switchgear` | equipment | 0.95 | auto | single_building `ahu1` |
| 5 | point.type | type | `points?, sensors?, analog, binary, multi state, input, output` | point | 0.90 | auto | single_building `p1` |
| 6 | source.type | root type | `server, system, source` | source | 0.90 | auto | single_building `srv` |
| 7 | equipment.name | name | same words as rule 4 | equipment | 0.90 | auto | single_building `ch1` |
| 8 | point.name | leaf name | `temp(?:erature)?, humidity, setpoint, status, alarm, kw, flow, pressure, speed` | point | 0.80 | review | bacnet_flat `bacnet:device:1003` |
| 9 | zone.name | name | `rooms?, offices?, lobby, corridor, zone, area, space` | zone | 0.80 | review | single_building `z2` |
| 10 | building.name | name | `building, tower, campus, block` | building | 0.90 | auto | multi_building `b3` |
| 11 | floor.name | name | `floor, level, storey, basement, roof` | floor | 0.90 | auto | multi_building `b3f1` |
| 12 | floor.token | name | `[lf]\d{1,2}` | floor | 0.60 | review | odd_names `a13` |
| 13 | folder.type | type | `folder, group, container, directory` | folder | 0.90 | auto | empty_folders `e1` |
| - | folder.structure | no rule, has children | - | folder | 0.60 | review | empty_folders `e4` |
| - | (none) | no rule, no children | - | unknown | 0.00 | review | empty_folders `e2` |

The reason stored on a proposal is `<rule id>: '<matched word>'`.

## State [verified, spec decision 10]
- `auto_approved` when confidence >= **0.85** (exactly 0.85 auto-approves) and the asset match (below) is clean; otherwise `needs_review`.
- `unknown` (0.0) and every 0.60 / 0.80 rule always need review. A safety node follows the same confidence rule (see Safety).

## Safety [verified, spec decision 7]
- Text = vendor type + name + path, lower-cased. Whole tokens `outdoor`, `outdoors`, `indoor`, `indoors` are removed, then EVERY non `a-z0-9` character is removed (no spaces). Safety if it contains any of these **substrings**: `fire`, `smoke`, `sprinkler`, `emerg`, `lifesafety`, `door`, `access`, `egress`, `evac`, `facp`, `fsd`; or if the lower-cased, space-separated text has the WHOLE WORD `epo` or `ats` (they appear inside ordinary words such as `stats`). So `FireAlarmPanel2`, `EMERGENCYPOWER`, `Door01`, `Smoke3`, `Life-Safety`, `Gen 1 Emerg.`, `EPO Status`, `FSD-3 End Switch`, `FACP`, `ATS` are caught; `Outdoor Air Temp` is not, `Outdoor Door` and `Door 3` are. **[assumed]** the abbreviation list (emerg, facp, fsd, epo, ats) must be confirmed against a real site; flagging too much is the safe direction. Names in Arabic or other languages are out of scope (limit L1).
- Inheritance: a node is safety when itself or ANY ancestor is (the parent chain is walked, cycle-safe, stops at a missing parent). A node with an empty or missing path is still caught through its parents. An orphan cannot inherit from its missing parent; only its own path can flag it.
- **Owner decision 2026-12-21 (Discovery 1.7.0), same for every client:** a safety node is `auto_approved` when its confidence is >= 0.85 and its asset match is clean, like any node; `safety` stays True (the dashboard shows "auto-confirmed, not checked by a person"). The one rule lives in `classify.state_for` (constant `SAFETY_ALWAYS_REVIEW = False`); a stricter rule is an edit there only. A safety node below 0.85, unknown, or fuzzy-matched still needs review (the exemption removes only "safety always needs review"; it does not hide uncertainty). The audit line for a run that auto-approved a safety item reads "auto-approved by discovery (safety item)" (counts only: nodes, auto_approved, needs_review, safety).
- The CEO blueprint (Self-Service Blueprint section 5: customer approval for ambiguous or safety-relevant mappings) differs: the owner decision stands; a CEO waiver is the owner's to ask for.
- Migration 029 has `CHECK (NOT safety OR state <> 'auto_approved')`: it must be relaxed by a new migration before this rule can store a row (not built here).

## Multi-building [verified, spec decision 11]
More than one node classified `building` (by type or name) in one classification sets `multi_building` and sends every building node to review with the reason suffix `needs review: multi-building source`. One source = one building; the proposed building is always the source's `data_sources.building_id`. Nothing is matched to Core buildings by name.

## Equipment-to-asset matching [verified]
Only for `equipment` nodes, against the assets of the source's building (read-only). Name and asset code normalised as above.
- Exact name or code: score 1.0. Otherwise `difflib` ratio >= 0.8 against name or code, counting only a name or code whose numbers equal the node's (`Chiller 3` never gets `Chiller 1`; `01` = `1`); a name without digits still finds candidates; at most 3 candidates, best first, ties by asset id.
- Best candidate below 1.0 -> review. Two or more candidates with the top score -> review (reason `asset match is not exact or not unique`).
- No candidate: no match, state decided by the rule alone. Core rows are never written.

## Metric suggestions [verified]
Only for `point` and `equipment` nodes; words of vendor type + name. Canonical names and units from `metric_types` (seed `db/init/anzma_schema_and_seed.sql`):

| words | metric_type | canonical unit |
|---|---|---|
| temp, temperature | `temperature` | C |
| humidity, rh | `humidity` | % |
| kw, power | `power_kw` | kW |
| smoke | `smoke_level` | %/m |

Raw nodes carry no units, so no unit rule exists yet. No rule = no suggestion. The mapping engine is never called.

## Carry-over of decisions [verified, `impl/review.py`]
A new classification copies an earlier approve/reject (with who and when) onto the same `external_id` only when the kind is unchanged and the new state is `needs_review`. A changed kind goes back to review. Auto-approved rows are not overwritten.

## What each protocol really exposes about structure and links
| source | what reaches Discovery | links | label |
|---|---|---|---|
| EcoStruxure EBO (EWS) | every listed container (`00` id: folder, structure, device, mentaprogram, other; `graphic` never expanded) with EBO's own type (`unknown` when EBO gives none); parent = the container whose listing returned it; walk root and nodes of a resumed walk have no parent; path = ancestor names. Value items are points, not tree nodes. Root type `server` only when the root holds values. | containment only | [verified] `connectors/ebo_ews/discovery.py`, `DESIGN.md` |
| BACnet/IP | flat list of devices: type `bacnet_device`, parent none, path none, name = device object-name (may be missing). No network, router, Structured View or object level in the tree. | none | [verified] `connectors/bacnet_ip/connector.py` `discover_nodes` |
| MQTT | no discovery: the connector reads only the exact topics of an approved mapping. Topic levels as a tree = slice 5. | none | [verified] `connectors/mqtt/connector.py`; tree shape [assumed] |
| SQL catalogue | not built (slice 5, catalogue only). | none | [verified] absent |

Consequences [verified by fixtures]: a BACnet device is a root leaf, `bacnet device` matches no type rule, so its kind comes from its name only (else `unknown`). An EBO container typed `folder` takes the kind its name says (rule order: `folder.type` is last). No source states feeds/serves links; any link must come from a stated rule (3.7, 3.8).

## Known limits
| id | limit | effect | fixture |
|---|---|---|---|
| L1 | non-Latin names (Arabic, accented letters) lose their letters | `unknown` / `folder` 0.60, review | odd_names `a1`, `a2`, `a11` |
| L2 | names glued without separators (`Room1Temp`, `FireAlarmPanel2`) do not match word rules | `unknown`, review (safety still caught: it uses substrings) | odd_names `a5`, safety `s6` |
| L3 | vendor or trade abbreviations not in the lists (RTU, Gen, others) | no kind, review; safety abbreviations beyond emerg, facp, fsd, epo, ats are NOT flagged | odd_names `a9` |
| L4 | `outdoor` / `indoor` are removed only as whole tokens | a glued `OutdoorAirTemp` still hits `door` (over-flagged, safe side) | - |
| L5 | a folder named like a building gets `building` 0.90 even when it is only a grouping | review only when several buildings are found | multi_building `b3` |
| L6 | an equipment word beats a zone word, a value word on a leaf beats a zone word, `L1`/`F1` is a floor only when nothing else matches | `Pump Status` (leaf) is equipment | odd_names `a7`, `a8` |
| L7 | asset similarity requires equal numbers; names that differ only in letters still match | `Chiller 3` has no candidate | single_building `ch1` |
| L8 | no unit signal (raw nodes carry no units) | metric suggestions from words only | - |
