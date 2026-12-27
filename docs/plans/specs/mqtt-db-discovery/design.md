# MQTT and database discovery through connectors: design

Status: **DRAFT, 2026-12-23. Q1-Q7 decided by Amr, Q8 open. Stage 1 (Core, Q4) and stages 2-4 built 2026-12-27 (fakes only); stage 5 not done.**
Written from code and documents read on 2026-12-23. No stack, database or broker was run.

## 1. Goal

An MQTT broker or a client database is read by its connector and shows up in the same merged tree as every other source
(Building -> Floor -> Room -> System -> Device, see `../connector-labels/spec.md`).

Fixed rules this design keeps:
- The connector says what things mean. Discovery copies labels and has no word list (`connector-labels/spec.md`, rule 1).
- Nothing is guessed. A label the source or the installer did not state is empty.
- Read-only. No publish, no write, no control path (`docs/CONNECTOR_ARCHITECTURE.md` section 12, Roles).
- Core's Discovery box never talks to a client system, broker or database. Only the connector does.

Not in this design: live telemetry from a database, MQTT history, Sparkplug B (a payload standard that describes devices),
charts, a screen for editing the settings below, any real system (tests come after submission).

## 2. What exists today (checked in code)

| Fact | Where |
|---|---|
| An MQTT connector exists. It only reads current values of exact topics from an approved mapping | `connectors/mqtt/connector.py:95-103`, `registration.py:47-77` |
| It has no discovery and no `discovery.raw_tree` | `connectors/mqtt/descriptor.json:4-17` |
| Its client refuses wildcard topics (`+`, `#`), so it cannot list anything | `connectors/mqtt/client.py:99-101` |
| The codec can already encode a wildcard subscription, and the simulator serves one | `connectors/mqtt/codec.py:32-45,56-60`, `simulator.py:3` |
| MQTT defines no payload; the adapter's own convention carries value, timestamp, state, and no names or places | `connectors/mqtt/payload.py:1-7` |
| Listen window 0.1 to 60 s, default 5 s; TLS on by default; cleartext to a public address refused | `config.py:45,51-57`, `transport.py:60-76` |
| There is **no database connector** | `connectors/runtime/builtin.py:12-20` registers Reference REST, EBO, BACnet, MQTT |
| `psycopg` (PostgreSQL driver) is a project dependency; the runtime image does not install it | `requirements.txt:3`, `connectors/runtime/Dockerfile:12-15` |

What a new connector must provide (the runtime and Core do not change for this):

| Need | Where |
|---|---|
| `discovery.raw_tree` in the descriptor, and `discover_nodes(cursor, limit) -> Page` | `connectors/runtime/discovery.py:68`, `connectors/sdk/capabilities.py:29` |
| `discovery.points` and `discover_points`, or nodes that hold points are reported `points_not_listed` | `runtime/discovery.py:128-149` |
| Every node is a `LabelledNode` (inventory/1.3), or none is | `runtime/discovery.py:151-153`, `connectors/sdk/inventory_v13.py:28-35` |
| Ids at most 128 characters; `system`, `number`, `vendor` printable, at most 128 | `connectors/sdk/inventory.py:37`, `inventory_v13.py:56-60` |
| At most 50,000 nodes and 200,000 points | `runtime/discovery.py:24` |
| `source_code` set on the instance, instance RUNNING | `runtime/discovery.py:70-71`, `runtime/lifecycle.py:307-314` |
| A page with `complete=False` makes the whole snapshot incomplete | `runtime/discovery.py:124,147-150` |

## 3. Where the labels come from

**MQTT.** A topic is only a path such as `a/b/c`. Nothing in MQTT says which level is a floor or a system.
**Database.** A schema is tables and columns. It holds no list of floors or devices. Those are rows in some table.

So in both cases the source alone cannot label anything. Someone at the client must state it once, to the connector.
Discovery still reads no client database: it receives labelled nodes, as from any source.

## 4. MQTT: approaches

| | Approach | For | Against |
|---|---|---|---|
| **A (pick)** | The installer states a **topic layout** in the instance settings, e.g. `site/{floor_number}/{room}/{system}/{device}/{point}` | One line per site. Nothing inferred. Also gives the subscription filter | Only fits a broker with a regular topic tree. One layout per instance |
| B | The installer supplies a **point list file** (topic, floor, system, ...). The CEO integration blueprint asks for CSV/Excel import when live discovery is limited | Fits irregular topics. Complete by definition | Manual row per point. Goes stale. Not really discovery |
| C | Subscribe to `#` and list every topic as `other` | No setup | Every item is "Unlabelled" and cannot be placed (only rooms and devices can, `discovery/impl/site.py:31`). Reads the whole broker |

**Pick A.** B is the later fallback for an irregular site. C is rejected.

### How A works

- One new optional setting, `topic_layout`. Placeholders are whole levels: `{building}`, `{building_number}`, `{floor}`,
  `{floor_number}`, `{room}`, `{system}`, `{device}`, `{point}`. Other levels are literal text. `{device}` and `{point}`
  are required and `{point}` is last. Anything else is refused when the instance is validated.
- The filter is the layout with each placeholder replaced by `+`. There is no separate filter setting and never a bare `#`.
  A layout with no literal level and fewer than three levels is refused as too broad.
- `discover_nodes`: on the first page, open one session (client id suffix `-d`, so it never drops a poll), subscribe, collect
  **topic names only** for `discover_seconds`, build the nodes, keep them for the next pages.

| Node | Id | Labels |
|---|---|---|
| building, floor, room | `mqtt:<topic prefix>` | `role`; `number` only from a `{..._number}` level, copied as is |
| device | `mqtt:<topic prefix>` | `role=device`, `system` = the text of the `{system}` level |
| point | `mqtt:<full topic>` (the same id the Site Mapping uses, `connectors/mqtt/mapping.py`) | on its device |

`category`, `safety` and `vendor` are always empty: a topic cannot state them.

- **Missing levels** follow the existing rules: no floor goes to Needs placing `no_floor`, no system to `no_system`.
  The layout may give `{floor}` (a name) instead of `{floor_number}`; it then matches no other source's floor. A segment
  like `L03` stays `L03`; it is not parsed into `3`.
- **As built (stage 2, 2026-12-27, simulator tests only):** places must come in the order building, floor, room, device, once
  each; `{system}` is before `{device}`. A `{system}` level above a place is written `+` in that place's id (`mqtt:s/+/3`), so
  one floor is not split per system. Points have `data_type` `unknown`.
- **Skipped, never repaired:** a topic over 123 characters (the id limit with the prefix), or a segment that is empty or not printable.
  Topics with another depth than the layout are not received at all.
- **Never complete.** A quiet topic cannot be seen, so every MQTT page says `complete=False`. Two effects today:
  the source never shows as healthy (`discovery/impl/box.py:320`), and every node carries the `discovery_incomplete` gap
  (`impl/engine.py:88`). Both are honest. See Q3.
- **Core fix (Q4), built 2026-12-27 (stage 1).** On an incomplete run a node that is not listed keeps its earlier status
  (`impl/engine.py` `keep_unlisted`, `impl/box.py` `_store`), so a quiet MQTT device does not "disappear".

## 5. Database: approaches

| | Approach | For | Against |
|---|---|---|---|
| **A (pick)** | The client IT creates two **read-only views** with fixed column names and grants the account SELECT on them only | No table names or SQL in settings. The client controls exactly what Anzma sees. Complete listing. Same code for every client | The client must write two views: more than "give us a read-only account". Reads rows |
| B | Read the **schema catalogue only** (schemas, tables, columns) | Nothing to set up; matches the earlier wording | No floors, systems or devices. Everything is "Unlabelled". Not useful to a manager |
| C | Settings name the client's own tables and columns | No change in the client database | The connector builds SQL from settings (injection risk), needs joins, differs per site |

**Pick A, approved by Amr (Q1).** It is an exception to a written non-goal:
`../discovery/discovery-box-design.md`, Non-goals: "Reading query history or data content of a client database is not in
scope; schema and index catalogue only". A reads rows, limited to an asset list the client chose to expose.

### How A works

```
anzma_nodes  (external_id, parent_id, role, name, system, category, safety, number, vendor)
anzma_points (external_id, node_id, name, data_type, unit)
```
- The columns are the inventory/1.3 labels one for one. `role` empty means `other`; a `category` outside the five means empty.
- No values, readings or timestamps are selected.
- Both views are read in one read-only transaction on the first page, then paged from memory, so a change during the walk
  cannot break a parent link.
- A bad row (id too long, unprintable text, duplicate id) is skipped and the listing is marked incomplete. A point whose node
  is not listed is skipped the same way. A node with points gets `holds_points=True`; without the points view every node
  would be flagged "no data" falsely.
- A missing view or column is a fixed source error, never an empty tree.
- Capabilities: `discovery.raw_tree`, `discovery.points`. Nothing else in this design.
- **As built (stage 3, 2026-12-27, fake connection only):** every row of a repeated id is skipped (choosing one would be a guess). A node
  whose parent is not listed, or that is in a parent loop, is kept without a parent and the listing says incomplete. An unknown `role`
  is `other`. Text columns are cut at 129 characters in the SELECT, so a huge value is skipped as too long without being transferred.

## Limits found in review (2026-12-27)

- The 50,000 limit is per building, across all sources and including missing items; past it the building tree answers
  `SITE_TOO_LARGE`. The refusal added here covers only one source's listed and kept items.
- Practical limit about 6,000 devices with points at the default 600 s walk (reasoned from the 0.1 s pause per device, not measured), less
  for MQTT, whose listen window counts. Raise `ANZMA_DISCOVERY_WALK_SECONDS` (at most 3600) and Core's `ANZMA_DISCOVERY_TIMEOUT_SECONDS`.
- Nothing is cleared yet (no expiry, owner's decision): items kept from a wrong MQTT layout or from removed devices stay active, and the
  same for a database source while a bad row keeps it incomplete. A run that would exceed 50,000 nodes with the kept items is refused.
- Restrict publish rights under the MQTT prefix at the broker: any topic published there becomes an item.

## 6. Read-only and security rules

| Topic | MQTT | Database |
|---|---|---|
| Account | Subscribe only, limited by the broker's access list to the layout's prefix | SELECT on the two views only; no other grant |
| No writing | The encoder cannot build PUBLISH (`codec.py` docstring) | Fixed SELECT statements; session `default_transaction_read_only=on` |
| Credentials | `password` as a secret reference, as today | The same. Separate settings for host, port, database, user; a connection string (DSN) is never accepted |
| Network (SSRF: being tricked into calling an internal address) | Existing guard, `transport.py:60-78` | Host from instance settings only; resolve, apply `peer_blocked(strict=False)`, connect to that address; refuse `/` and `,` in the host |
| Encryption | TLS verified by default | TLS with certificate and host name verified by default; cleartext needs `allow_cleartext` and a non-public address |
| Limits | Window `discover_seconds` (default 60, 1 to 300); topic cap 50,000; existing packet cap | `statement_timeout` 30 s; connect timeout; `LIMIT` = node or point cap + 1; over the cap is refused, not cut |
| Errors and logs | Fixed categories | The driver's text can hold host and user: map to a category and drop the text |
| Content | Payloads are dropped unread and never stored. Topic names are untrusted text | Only the listed columns. Every text is untrusted |

The tree is sensitive: a topic or a view can carry a person's name or card number. The install note must say to leave people
out of the layout prefix and the views. An automatic filter would be a word list, so none is designed.

While an MQTT window is open the instance cannot poll (`lifecycle.py:307-314`, one run at a time), so up to 5 minutes of
readings can be missed during a walk.

## 7. Stages

Each stage stops for Amr's OK. Tests use fakes only: the existing in-process MQTT simulator, and a fake database connection
object injected into the connector (like `transport_factory`). No Docker, no real database, no real broker.

| # | Stage | Done when |
|---|---|---|
| 0 | Amr's questions answered, Q8 confirmed, his OK to start; notice to Ahmed | Written here |
| 1 | Core: a partial listing marks nothing missing (Q4) | New test fails first; complete runs behave as before; no other expected result changes without Amr's OK |
| 2 | MQTT: `topic_layout`, `discover_seconds`, wildcard listing, `discover_nodes`, `discover_points`, descriptor | Simulator tests: labels as stated; bad layout refused; refused subscription is an error, not an empty tree; long and unprintable topics skipped; no PUBLISH sent; snapshot says incomplete. Existing MQTT tests pass |
| 3 | Database connector (PostgreSQL) with the two-view contract, image dependency, install note with sample views | Fake-connection tests: labels copied; only the fixed SELECTs run, in a read-only transaction; bad rows skipped; missing view errors; blocked addresses refused; no secret or driver text in any error; SDK conformance passes |
| 4 | Both through runtime discover, Discovery and the merged tree, in one test with fakes | An MQTT source, a database source and a labelled REST source in one building give one floor per client number |
| 5 | Security review and independent verdict | PASS |

Agents, when building: `connector-engineer` (stages 2-4; skills `ponytail`, `superpowers:test-driven-development`),
`software-engineer` (stage 1; same skills), `security-reviewer` (stage 5), `work-auditor` after each step
(`superpowers:verification-before-completion`). No agent was used to write this draft.

Not proven by any of this: a real broker or database, real topic naming, real view content.

## 8. What is Ahmed's

The sources disagree, so Amr should say which holds:
- v0.2 architecture, sections 4 and 17: **Amr** owns the connector runtime and `connectors/sdk`; **Ahmed** owns canonical
  semantics and cross-reviews every external mapping.
- The task for this document calls the connector platform Ahmed's.

Until then, for this design:
| Item | Ahmed's part |
|---|---|
| Topic layout and view contract (they are external mappings) | Review (v0.2 section 17) |
| `data_sources` rows and keys for the new sources, Ingestion box | His table and box (`discovery-box-design.md`, decision 11). No change needed here |
| Connector runtime image and new adapter | His if the platform is his; otherwise notice only |

No migration, no new route, no change to the inventory contract.

## 9. Decisions and open question

Amr, 2026-12-23, on the recommendations below (relayed by the hand-over session): "I accept all of your notes".
**Q1-Q7: accepted as recommended.** Q8 asks for a confirmation, which that answer does not give, so it stays open.
He wants to ask questions first: **do not start building.**

| # | Question | Recommendation (Q1-Q7 = the decision) |
|---|---|---|
| Q1 | May the database connector read rows of two client-made views? This changes a written non-goal | Yes, asset list only. Otherwise only approach B is possible, which puts nothing useful in the tree |
| Q2 | Which databases first? | PostgreSQL only: the driver is already a dependency. Add SQL Server when a real client needs it (new dependency) |
| Q3 | MQTT can never claim a complete listing. Accept that an MQTT source shows "may be incomplete" for good? | Yes. Claiming complete would be false |
| Q4 | Change Core so that a partial listing marks nothing missing? This also affects partial EBO and BACnet runs | Yes. A partial listing proves nothing about removal; the engine already says so for "no data" |
| Q5 | MQTT listen window? | 60 s by default, up to 300 s. Devices that publish less often appear at a later walk; there is one retry after 1 hour, then only on restart (`discovery-box-design.md` section 8) |
| Q6 | Is one stated layout or two views acceptable setup, given "the only manual step is a read-only account"? | Yes, and say so to the CEO: these sources cannot describe themselves |
| Q7 | Neither source can flag safety equipment. An MQTT device then shows no safety mark at all | Accept for now; same open item as in `../connector-labels/handover-2026-12-23.md`. A database view can send `safety` |
| Q8 | Who owns the connector platform (section 8)? | Confirm, so the notice goes to the right person |

## 10. Skipped on purpose

Point-list file import, several layouts per instance, Sparkplug B and vendor self-description topics, other database
engines, database telemetry, reading the schema catalogue. Add each when a real client needs it.
