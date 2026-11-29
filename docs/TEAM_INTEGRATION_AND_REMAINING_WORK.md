# Anzma AI Insight — Team Plan and Remaining Work

**Updated:** 29 November 2026
**Status:** Team execution plan aligned with the CEO's G1 integration assignment and BMS pilot direction. This document records planning and repository status; it does not claim unverified acceptance.

## 1. Current baseline

- GitHub `main` is at merge commit `4934f18`, containing both engineering workstreams. The separate source and temporary integration branches were deleted after the merge.
- The combined code has not yet received one complete regression and end-to-end run against that exact commit. Earlier results came from separately scoped runs and must not be combined into a single passing claim.
- Preserve the teammate's analytics/tool implementation. The overlapping G1 service path is to be reconciled through a reviewed adapter or parity-proven migration; do not overwrite the teammate's implementation.
- The reference connector is synthetic. No commercial BMS vendor or protocol implementation has been authorized.
- The setup screen currently tests connectivity; source registration, protected configuration, asset mapping, initial sync and last-sync status remain to be completed.

## 2. CEO direction, aligned

### Immediate assignment: G1 integration

Deliver one working Anzma AI Insight application. The customer journey must progress from a guided reference-source connection through ingestion to operational questions answered in Chat with evidence. Use one deterministic calculation path across API and Chat, preserve existing dashboard/incident behavior, and do not add competing analytics, a replacement frontend, or predictive-maintenance work.

The reference setup increment is to select the synthetic connector, enter protected connection details, test connectivity/capabilities, register the source, identify and map supported reference assets, start initial synchronization, show connection and last-sync status, and make ingested information available to Chat. Administrator authorization, protected secret storage and audit logging are prerequisites. The shared operator token is not the final customer authorization model.

### BMS is the first real system category

Prepare BMS connector qualification requirements for BACnet/IP, OPC UA and available REST interfaces in parallel with G1. The first pilot focus is HVAC equipment, temperatures, setpoints, alarms, operating status, availability and energy where a selected BMS actually exposes them. Do not assume any category or historical access exists.

The immediate deliverable is a concise BMS pilot-readiness checklist. Actual vendor/protocol implementation starts only after a suitable BMS platform and access environment are confirmed and integration is authorized. The outcome must be a reusable self-service connector pattern, not a customer-specific application.

### Platform observability: Graphite

**Planning direction:** Graphite is a required target platform service, not a customer building-system connector or a business-telemetry historian. It is not installed yet.

Use it to store and graph numeric platform metrics: host/container CPU and RAM, API/database health, connector retries and sync status, and model latency plus provider-reported token counts. Add instrumentation in Anzma; Graphite does not collect metrics by itself. For the local Ollama path, use reported input/output token and timing counters when present. Never send prompts, answers, credentials, personal data or raw building records as metrics.

Metric emission must be bounded and non-blocking so a Graphite outage does not stop ingestion, deterministic analysis or Chat. Include Graphite and its collector/storage in the required deployment target, then qualify the complete stack against the 8 GB profile at G5. If it exceeds the agreed resource budget, optimize or revise the hardware requirement before release; do not silently remove a required service.

## 3. G0–G5 execution plan

| Gate | Team work and deliverables | Exit evidence |
|---|---|---|
| **G0 — Baseline and decisions** | Preserve the merged baseline; record exact commands and environments; settle internal connector, event, analytics and migration contracts; capture the resource baseline; define Graphite metric names, dimensions, privacy boundaries and resource budget. | One reviewed commit baseline; approved internal contracts; test evidence tied to that commit; no unsupported customer claims. |
| **G1 — Integrated reference connection and Chat (current priority)** | Reconcile event semantics and migration behavior; preserve the teammate's tool implementation while making one deterministic path serve API and Chat; connect evidence validation; finish the protected synthetic-reference setup journey through registration, mapping, initial sync and sync status. | One application runs the full setup → ingest → question → evidence journey; required door/offline questions use the same calculation path; incomplete/unavailable data is handled honestly; combined regression, negative and recovery results are recorded. |
| **G2 — Discovery and semantic mapping** | Add source capability, equipment and point discovery; show supported, unsupported, empty and uncertain states; propose rule-first mappings with evidence/confidence and require human approval. Qualify the reusable BMS connector boundary for BACnet/IP, OPC UA and REST. | Inventory and mapping fixtures reconcile to source data; approved mappings persist with audit; capability limits are visible; no actual vendor integration before platform/access confirmation and authorization. |
| **G3 — KPI activation and evidence** | Add a KPI catalog with ready/needs-input/unavailable states. Enable the BMS pilot KPIs only where data, history, permissions and quality allow. Keep maintenance candidates clearly labeled and scores unavailable when coverage or formula approval is missing. | Deterministic results reconcile to raw records, include evidence and coverage limits, and return blocked/unknown rather than inventing missing values. |
| **G4 — Shared experiences** | Make Chat, dashboards, reports and live alert investigation reuse authorized analytical results and evidence. Complete result snapshots, report export, saved dashboards, alert IDs/replay/reconnect and embedded chat controls. Keep Graphite's internal platform-operations view separate from customer building dashboards. | The same authorized result and evidence appear consistently across surfaces; replay, scope and embed security cases pass. |
| **G5 — Release qualification** | Include the required Graphite service, collector and storage in the customer-managed server/VM deployment. Complete fresh install, upgrade, backup/restore, resource/performance, security, privacy and recovery checks; prepare demo, limitations and handover; obtain independent QA. | Reproducible release candidate on a second environment; full stack meets the measured hardware profile including 8 GB target decision; independent QA and commit-specific evidence recorded. |

## 4. BMS pilot-readiness checklist

Collect and validate these before authorizing a real connector:

- BMS vendor, product/version, site environment and authorized technical contact.
- Connection topology, endpoint/network route, protocol/interface and required security settings.
- Read-only account, permitted operations, credential delivery/rotation method and audit expectations.
- Supported discovery methods and expected equipment/point inventory output.
- Equipment hierarchy and stable identifiers; point identifiers, names, descriptions, types, units, ranges and quality/status metadata.
- Availability of current values, historical values, retention/window limits, timestamp/time-zone semantics and pagination/rate limits.
- Alarm/event subscription or polling support, event identifiers, acknowledgement semantics and reconnect/replay limits.
- Mapping of equipment and points to canonical HVAC/assets/KPI concepts, with unsupported and ambiguous mappings surfaced for review.
- Explicit availability of each requested category: temperatures, setpoints, alarms, operating status, availability and energy.

## 5. Shared risks and team controls

- **Duplicate analytics:** the service implementation currently answers the G1 API/Chat path while separate ToolSpec/Envelope modules implement overlapping door/offline analyses. Keep the teammate's implementation intact; prove parity and route consumers through one reviewed calculation contract before retiring or wrapping duplicates. Maintenance candidates has no equivalent in the G1 service path.
- **Event vocabulary:** the two migration 014 files have distinct ledger names and are applied in filename order, but the connector's `offline_start/offline_end` vocabulary is not yet classified by the catalogue's availability pairing model. Agree and test an explicit source-to-canonical mapping; never infer an outage from silence.
- **Evidence and AI:** wire evidence/numeric guards into the active tool-to-answer path. The model may explain validated results but must not alter numbers, invent evidence, diagnose unsupported causes or initiate control actions.
- **Identity and secrets:** source/asset mapping is not user-role authorization. Implement scoped administrator access, protected credentials and audit before source registration; keep personnel queries and automated control disabled.
- **BMS scope:** BMS is the first category for preparation, not blanket support for all vendors, data categories or histories. Actual protocol work waits for a confirmed platform, access and authorization.
- **Graphite resources/privacy:** instrument only bounded numeric metrics; set sampling/retention; keep the service private; measure full-stack CPU/RAM/storage; ensure metrics failure does not interrupt operations.
- **Verification:** prior counts are separate run reports. A high test count alone is not acceptance. Run the combined suite at one named commit and have independent QA review it.

## 6. Immediate team sequence

1. Establish the verified baseline for `main` commit `4934f18` using the intended disposable environment.
2. Reconcile migration/event mapping and analytics contracts while preserving the teammate's tool modules; prove one API/Chat result path.
3. Complete and verify the synthetic reference setup-to-chat journey.
4. Prepare the BMS pilot-readiness checklist in parallel; do not build a real vendor connector yet.
5. Implement the Graphite service/instrumentation work as a cross-cutting platform requirement, then measure it as part of G5 sizing.
6. Record test evidence, limitations and remaining independent QA gates before calling G1 or any later gate passed.

All ownership in this plan is by team workstream and review role. No individual is credited for deliverables here. The CEO retains product and customer-policy decisions; the engineering team owns implementation choices within those approved boundaries.
