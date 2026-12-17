# Discovery box: design (draft v1, 2026-12-17)

Status: approved by the owner (Amr) in chat on 2026-12-17 as the plan to build from. Slice 1 is authorised. Later slices need the owner's OK one at a time.

## Intent and why
When Anzma is installed at a client site and integrated with their systems, the product must show the client's real estate on the first dashboard open: all buildings, floors, systems and assets as a tree, their physical and logical links, the KPIs, health and freshness, and the **gaps** (assets with no data, links that are broken, points that are not mapped). No demo data. Showing gaps is part of the product mission.

## Roles (owner decision)
- **Connector box:** translator and middleware only. Speaks every protocol (EBO, BACnet, MQTT, databases, CCTV and others) with the client's systems. Reads, returns raw results in one common shape, applies an approved mapping during collection. It does no classification.
- **Discovery box (new, Core side):** reads the raw result, maps, classifies, builds and stores the logical tree, compares runs, publishes gaps. It never talks to a vendor and never imports connector code.
- **Core consumers** (dashboards, alerts, freshness, chat): read the tree only through the Discovery public API.
- Separate boxes so a connector change never forces a change elsewhere.

## Goals
- One tree per site: site, building, floor, system, asset, point. Two views: physical (where) and logical (what feeds or controls what). The client's source systems (BMS, CCTV and others) are nodes too, with connection health.
- Fully automatic after install. The only manual step is the client IT giving a read-only account.
- Re-run discovery later (system added, removed, moved) and compare with the last run: new, changed, missing. Missing is kept and marked, never deleted.
- Folders and containers with no data are shown as "asset, no data" gaps with a reason.
- Every classification carries a confidence value and stays editable on the dashboard. The system approves its own mapping automatically and writes an audit line ("auto-approved by discovery").

## Non-goals
- No control, write or acknowledge path toward customer systems (read-only is the trust boundary).
- No AI-invented structure or metrics: classification is deterministic rules first.
- Reading query history or data content of a client database is not in scope; schema and index catalogue only, through a read-only account, and only in a later slice.
- Saving manual mapping edits is a later slice.

## Anti-goals (failure even if it "works")
- A dashboard that looks healthy because a failed or partial discovery was hidden.
- Any demo or seed data shown as the client's data.
- Discovery code that depends on one vendor (EBO is only the first example).

## Constraints
- Black-box rules: public `api.py` Protocol with `CONTRACT_VERSION`, `errors.py`, private `impl/`; all SQL in the DB box; wiring in `app/shell`; the import-guard allowlist may only shrink.
- Connector runtime stays a separate process and imports nothing from `app/`.
- Core, connector and dashboard run on the same client site, so Discovery may call the local connector runtime directly (token-protected, read-only).
- Core accepts inventory contract versions exactly; v1.2 needs a matching, documented MINOR change first.
- Tests never connect to a live database. Goldens are not re-recorded without the owner's decision.

## Approaches considered
- **A. New Discovery box (chosen):** separate owner, clean contract, connector stays passive. Costs more up front and needs a runtime "discover" call.
- **B. Inside the Ingestion box:** cheapest, but mixes two owners and breaks the owner's separate-box rule.
- **C. Connector classifies and pushes the tree:** least Core work, but makes the connector active and vendor-specific; contradicts the owner's roles.

## Architecture
```
Client systems -- vendor protocols --> CONNECTOR box (translator)
                                         | inventory/1.2 raw tree (read-only, on request)
                                         v
                                     DISCOVERY box -- DB box (own tables)
                                         | public API
                      Dashboards, Alerts, Freshness, Chat
```
Chat reaches the connector only through a typed Core tool (default, owner may change it), so scope, audit and evidence checks still apply.

### Contracts
1. **Connector side:** capability `discovery.raw_tree`; inventory snapshot v1.2 (additive) carrying every node (folder or value-holder) with vendor type, parent and path; runtime call `POST /v1/instances/{id}/discover` (read-only, token). Today the runtime has no such call, and MQTT has no discovery at all.
2. **Discovery box API (Protocol, `CONTRACT_VERSION` 1.1.0, built in slice 1):** `run_discovery_from_nodes`, `run_discovery_from_inventory`, `latest_tree`, `diff_runs`, `gaps`, `health`. Decisions recorded 2026-12-17:
   - **Gap reasons:** `no_data`, `discovery_incomplete`, `orphan_parent_missing`, `unmapped_points` and `parent_cycle` (a cycle is cut once, at the smallest external_id, and that node is flagged). A node stores EVERY reason that applies (no priority); `gaps()` returns one entry per node and reason. An incomplete listing never claims `no_data`.
   - **Missing:** a node that disappears is kept and marked `missing`. `run.missing_count` = all nodes currently marked missing; `diff.missing` = nodes that went missing in that run.
   - **Returned:** a node marked missing in the earlier run and listed again is `diff.returned` (and `run.returned_count`), not `new`.
   - **Inventory adapter:** empty-string optional fields count as not given (None; empty asset type = "unknown"); an empty external_id is refused; more than 50,000 nodes is refused. Private `ConnectorGateway` interface; first implementation is HTTP to the local runtime.
3. **Stored data (DB box):** discovery runs; raw nodes; classified tree nodes (kind, parent, confidence, status, gap reason); logical links; mapping proposals; audit log.
4. **Classification:** rules over hierarchy, names and vendor types; each result has a confidence; low confidence is shown as "needs review", never dropped.

## Slices (each ends with tests and the owner's OK)
1. Discovery box contract, tree-building from existing snapshot fixtures, run-to-run diff, gap detection, auto-approval audit. No connector or Core route change.
2. Inventory v1.2 contract, runtime `discover` call, EBO and BACnet raw-tree output.
3. Classification engine, matching to our buildings, metric suggestions.
4. Dashboards and alerts read the tree; gap display; unmapped counts.
5. MQTT discovery and the database-schema driver.

## Risks and open items
- Classification accuracy depends on client naming (mitigated by confidence and editing).
- Nothing is verified against a real client system; slices 1 to 4 run on fixtures.
- Owner's meeting changed the phase plan (EBO moved); the new plan has not been shared yet. Docs that say "EBO is Phase 1" are to be updated once it is.
- Matching rules and the Core `1.0` version blocker also need Ahmed's review where they touch his files.
