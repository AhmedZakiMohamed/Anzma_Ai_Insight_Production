# Anzma AI Insight Delivery Roadmap

**Updated:** 29 November 2026
**Purpose:** Sequence the CEO-approved product direction through G0–G5 while keeping implementation status, proposed engineering work and customer commitments distinct. Detailed current status and open integration risks are in [TEAM_INTEGRATION_AND_REMAINING_WORK.md](TEAM_INTEGRATION_AND_REMAINING_WORK.md).

## Product direction

Anzma Core is installed once on a supported customer-managed server or VM. Customer users access it through a browser. Independent connectors bring data from existing systems into a shared canonical model; approved analytics then serve Chat, dashboards, reports and alerts. The first real system category for qualification is BMS, while the current reference connector remains explicitly synthetic.

The desired customer flow is:

**Connect BMS → discover equipment and points → suggest semantic mappings → select supported KPIs → activate Chat, dashboards, reports and live alarms.**

BMS qualification preparation covers BACnet/IP, OPC UA and available REST interfaces. The initial pilot focus is HVAC equipment, temperatures, setpoints, alarms, operating status, equipment availability and energy only when exposed by the selected system. Do not assume that every BMS supports each category or provides history. Prepare the readiness checklist now; begin a vendor/protocol implementation only after a suitable platform and access environment are confirmed and authorized.

The release must remain reusable across customers. Avoid customer-specific forks, unsupported plug-and-play claims, personnel analytics, automated control, and predictive-maintenance claims outside approved scope.

## G0–G5 sequence

| Gate | Objective and work | Exit evidence |
|---|---|---|
| **G0 — Baseline and decisions** | Preserve the merged repository baseline at `main` commit `4934f18`. Record exact build/test commands and environment. Reconcile internal event, migration, identity and analytics contracts. Define Graphite metric scope, privacy boundary and resource budget. | Combined baseline is reproducible; decisions and limitations are recorded; test claims are tied to named commits. Previous separate-run counts are not presented as one combined pass. |
| **G1 — Integrated reference connection and Chat** | Make one working application around the synthetic reference connector. Complete connection setup, protected config, source registration, asset mapping, initial sync and sync status. Use one deterministic analytics path for API and Chat, with evidence, time-zone correctness and honest incomplete/unavailable responses. Preserve the teammate's analytics/tool implementation and existing Core behavior. | Actual application journey from reference setup through ingestion to an evidence-backed answer works. Combined regression, negative, security and recovery checks pass at one commit. |
| **G2 — Discovery and semantic mapping** | Discover connector capabilities, equipment, points and events. Suggest semantic mappings with evidence/confidence and require human approval. Show unsupported, empty, uncertain and unmapped items. Prepare and review BMS qualification for BACnet/IP, OPC UA and REST. | Inventory reconciles with the source; mapping approvals and audit persist; limits are visible; no real vendor is claimed qualified without an authorized environment and evidence. |
| **G3 — KPI activation and reliable insight** | Present a capability/KPI catalog with ready, needs-input and unavailable states. Activate only supported BMS measures. Keep maintenance candidates labeled as an assessment and withhold scores if coverage or formula approval is missing. Make AI explain validated deterministic results without changing values or inventing evidence. | Calculations reconcile to source records; evidence, coverage, quality and freshness are explicit; unsupported queries return clear blocked/unknown states. |
| **G4 — Shared experiences** | Reuse the same authorized result and evidence in Chat, dashboards, reports and live alert investigation. Deliver result snapshots, report export, saved dashboards, event-ID replay/reconnect and secure embedded Chat. Keep Graphite's platform-operations view distinct from customer building dashboards and alarms. | Shared results are consistent and scope-checked across experiences; report/dashboard/alert replay and embed security cases pass. |
| **G5 — Release qualification** | Qualify install, upgrade, backup/restore, security, recovery and performance on a second environment. Include required Graphite service, collector and storage in the target deployment. Measure total resource use on the 8 GB profile, record limitations and handover, and obtain independent QA. | Fresh install and upgrade work; resource budget is evidenced with Graphite running; restore, recovery, security and acceptance checks pass; independent QA and demo evidence are recorded for an immutable release. |

No calendar promises are attached until source access, implementation capacity and independent QA availability are confirmed.

## Cross-cutting platform requirement: Graphite

Graphite is a required target platform service for numeric operational metrics about Anzma itself—not a building-system connector, customer telemetry historian, AI model, or optional customer feature. It stores and graphs metrics; Anzma instrumentation and an appropriate collector must produce and send them.

The metric contract should cover host/container CPU and RAM, API and database health, connector retry/sync activity, model latency, and provider-reported input/output token counts. The local Ollama response provides token and timing counters when available. Metric emission must be bounded and non-blocking so a monitoring outage does not stop building-data ingestion, analytics or Chat. Never send prompts, answers, credentials, personal data or raw building records as metric values or dimensions.

Resource qualification must include the entire stack—Core, database, model runtime, Graphite, collector and persistent storage—under representative load. Set sampling, retention and bounded metric dimensions. If the 8 GB target cannot support the complete required stack, optimize it or seek approval to revise the hardware profile before release; do not silently omit Graphite.

## Team workstreams and checkpoints

- **Integration and platform:** preserve existing behavior; complete setup, source lifecycle, deployment and end-to-end API/Chat wiring.
- **Analytics and data:** preserve the existing tool implementation; reconcile event semantics, migrations and the single calculation contract; prove evidence and numeric integrity.
- **BMS qualification:** prepare the source-readiness checklist, then wait for an identified platform, access and authorization before vendor/protocol work.
- **Security and privacy:** establish scoped administrator permissions, protected credentials and audit before customer source configuration; keep personnel analysis and control actions disabled.
- **Observability and operations:** instrument bounded platform metrics, include Graphite in deployment, and qualify resource, retention, restart and backup behavior.
- **Independent QA:** verify the combined release candidate separately from implementation and report results against one immutable commit.

At each checkpoint, report **approved**, **proposed**, **implemented**, **verified**, and **still limited** separately. A merged codebase or high test count alone does not mean a CEO gate has passed.
