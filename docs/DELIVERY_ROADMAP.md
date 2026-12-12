# Anzma AI Insight Delivery Roadmap

**Updated:** 30 November 2026
**Purpose:** Sequence the product requirements in the CEO blueprints through G0–G5 while keeping source requirements, engineering proposals, implementation status and customer commitments distinct. Detailed current status and open risks are in [TEAM_INTEGRATION_AND_REMAINING_WORK.md](TEAM_INTEGRATION_AND_REMAINING_WORK.md).

## Product direction

Anzma Core is installed once on a supported customer-managed server or VM. Customer users access it through a browser. Independent connectors bring data from existing systems into a shared canonical model; approved analytics then serve Chat, dashboards, reports and alerts. The first real system category for qualification is BMS, while the current reference connector remains explicitly synthetic.

The desired customer flow is:

**Connect BMS → discover equipment and points → suggest semantic mappings → select supported KPIs → activate Chat, dashboards, reports and live alarms.**

BMS qualification preparation covers BACnet/IP, OPC UA and available REST interfaces. The initial pilot focus is HVAC equipment, temperatures, setpoints, alarms, operating status, equipment availability and energy only when exposed by the selected system. Do not assume that every BMS supports each category or provides history. Prepare the readiness checklist now; begin a vendor/protocol implementation only after a suitable platform and access environment are confirmed and authorized.

The release must remain reusable across customers. Avoid customer-specific forks, unsupported plug-and-play claims, personnel analytics, automated control, and predictive-maintenance claims outside approved scope.

The two self-service blueprints substantially overlap; the “4 Visuals” document adds the visual-concept section. Treat the four supplied images as illustrative concepts, not product screenshots or proof of implemented behavior. The engineering architecture file is marked **PROPOSED for CEO approval**; its concrete technical release standards guide implementation only where they do not conflict with the product blueprint or a later approved decision.

Keep the product system-independent. BMS is the first real category for pilot preparation and qualification; it is not the only category the platform is designed to support. Connector contracts and the canonical data path must remain reusable across BMS, access control, VMS, IoT/sensors and other supported systems.

Visual claims that exceed the written product promise remain unapproved: per-PC/desktop installation, “no engineering support” for arbitrary systems, universal plug-and-play, SaaS/black-box hosting, two-minute installation, predictive maintenance, work-order/control actions, and example KPI figures. The current written deployment direction is one customer-managed server/VM or approved cloud deployment with browser access and embedding only where authorized. v0.2 analysis is read-only; example figures are placeholders.

## G0–G5 sequence

| Gate | Objective and work | Exit evidence |
|---|---|---|
| **G0 — Production baseline and decisions (reopened)** | Establish a clean, reproducible baseline from the current integration: local `main` includes the latest fetched `origin/main` and is three commits ahead. The working tree contains uncommitted source, deployment, and documentation changes. Reconcile approved product requirements with proposed engineering standards; record environment, contracts, risks and supported claims. | One immutable, reviewed baseline; reproducible build and regression evidence tied to that commit; no unreviewed local delta or unsupported claim presented as accepted. Current verification is useful evidence but does not close this gate. |
| **G1 — Product guided connection, operational Chat, and Help from Anzma MVP** | Deliver a connector-agnostic customer path, using the synthetic reference connector only as the current contract example: test connection; register source; show source-observed inventory; review and approve mappings; start initial sync; show sync/freshness status; ask operational questions. Implement managed local identities behind a replaceable identity-provider boundary and full least-privilege roles scoped by building/site, system, and data category. Enforce authorization before data access in APIs, Chat tools, dashboards, reports, and alerts. Deliver Help from Anzma MVP: engineer-authored configurable forms, case intake/history, email notification to Anzma engineers, meeting requests, and privacy-bounded health/error reports. Keep one deterministic calculation path, evidence, time-zone correctness, and honest incomplete/unavailable responses. BMS remains the first real pilot category, not the only supported system category. | A customer-like user completes only permitted setup and operational workflows without code/SQL edits; out-of-scope access is denied before query execution; sync is recoverable and visible; required analytical questions match source evidence; a support case can be submitted, tracked, and notified without prohibited data; security, negative, recovery, and browser checks pass at one immutable commit. |
| **G2 — Discovery and semantic mapping** | Discover connector capabilities, equipment, points and events. Suggest semantic mappings with evidence/confidence and require human approval. Show unsupported, empty, uncertain and unmapped items. Prepare and review BMS qualification for BACnet/IP, OPC UA and REST. | Inventory reconciles with the source; mapping approvals and audit persist; limits are visible; no real vendor is claimed qualified without an authorized environment and evidence. |
| **G3 — KPI activation and reliable insight** | Present a capability/KPI catalog with ready, needs-input and unavailable states. Activate only supported BMS measures. Keep maintenance candidates labeled as an assessment and withhold scores if coverage or formula approval is missing. Make AI explain validated deterministic results without changing values or inventing evidence. | Calculations reconcile to source records; evidence, coverage, quality and freshness are explicit; unsupported queries return clear blocked/unknown states. |
| **G4 — Shared experiences** | Reuse the same authorized result and evidence in Chat, dashboards, reports and live alert investigation. Deliver result snapshots, report export, saved dashboards, event-ID replay/reconnect and secure embedded Chat. | Shared results are consistent and scope-checked across experiences; report/dashboard/alert replay and embed security cases pass. |
| **G5 — Release qualification** | Qualify install, upgrade, backup/restore, security, recovery and performance on a second environment. Qualify the Anzma support control plane, signed updates, customer approval policy, audit, and rollback. Measure total resource use against the approved hardware profile, record limitations and handover, and obtain independent QA. | Fresh install and upgrade work; the measured resource budget meets the approved hardware profile; support access and updates are customer-controlled, signed, audited, and recoverable; restore, recovery, security and acceptance checks pass; independent QA and demo evidence are recorded for an immutable release. |

No calendar promises are attached until source access, implementation capacity and independent QA availability are confirmed.

## Production baseline status (reviewed 29 November 2026)

- Local repository: branch `main` at `ec32c4e`, two commits ahead of `origin/main` (`145826c`), with one uncommitted change in the connector setup API. No push was made.
- The integrated API and Chat use the same canonical analytics facade, which delegates calculations to the existing typed domain tools. The old `app/services/analytics/operational.py` has no callers found in the application tree; it is not currently the active duplicate path.
- An isolated disposable verification run completed the synthetic connection check; the reference connector accepted 11 of 11 fixture events with no rejections; G1 connected Chat/API acceptance passed 3/3; focused connector, analytics facade and Chat unit checks passed 31/31. The temporary database/volume was removed afterward. These checks ran against a working-tree build, not an immutable clean commit, and are not independent QA.
- The existing product setup page still only tests connection. Browser source registration, mapping approval, initial sync and visible per-source sync status are not implemented. Therefore G1 is **not complete**.
- The persistent `anzma-core` services were left running and were not used as the test database. No production deployment or real BMS connector was qualified.

## Product gates versus v0.2 engineering increments

Keep the CEO blueprint's G0–G5 as the product acceptance gates. The proposed v0.2 engineering document uses a separate G0–G4 increment scheme; do not silently equate identically numbered gates. Its Connected Chat increment is a technical precursor to product G1. Map each v0.2 increment to the product criteria it actually demonstrates, and retain unimplemented product gates (especially discovery/mapping and KPI activation) as open work.

The familiar UI → API → business services → data access → database layering is a useful separation of responsibilities, not a complete description of the product topology. The production flow also includes independent vendor connectors, identity/authorization, canonical ingestion, deterministic analytics/evidence, and operational telemetry. These are logical boundaries; they do not require one deployment service per layer. The approved G1 identity direction is managed local accounts behind a replaceable identity-provider boundary; the deployment token is not a human role. Authorization uses role plus site/building, system, and data-category scope and is checked before data access across product surfaces.

## Connected support

Build Help from Anzma case intake and history, engineer-authored drag-and-drop forms, email notifications with secure case links, meeting requests, allow-listed health/error reporting, customer-reviewed diagnostics, case-scoped/time-limited vendor support access, and signed rollback-capable updates. See [SUPPORT_OPERATIONS_AND_REMOTE_MANAGEMENT.md](SUPPORT_OPERATIONS_AND_REMOTE_MANAGEMENT.md). The control plane and email delivery remain to be built before end-to-end support can be claimed.

## Team workstreams and checkpoints

- **Integration and platform:** preserve existing behavior; complete setup, source lifecycle, deployment and end-to-end API/Chat wiring.
- **Analytics and data:** preserve the existing tool implementation; reconcile event semantics, migrations and the single calculation contract; prove evidence and numeric integrity.
- **BMS qualification:** prepare the source-readiness checklist, then wait for an identified platform, access and authorization before vendor/protocol work.
- **Security and privacy:** establish scoped administrator permissions, protected credentials and audit before customer source configuration; keep personnel analysis and control actions disabled.
- **Operations:** keep liveness/readiness checks reliable and qualify install, restart, backup and recovery behavior.
- **Independent QA:** verify the combined release candidate separately from implementation and report results against one immutable commit.

At each checkpoint, report **approved**, **proposed**, **implemented**, **verified**, and **still limited** separately. A merged codebase or high test count alone does not mean a CEO gate has passed.
