# Anzma AI Insight — Team Plan and Remaining Work

**Updated:** 30 November 2026
**Status:** Production-focused working plan reset at G0. This document separates CEO product requirements, proposed engineering details, current code, and verified evidence. It does not claim product-gate acceptance from component tests.

## 1. Current baseline

- Local `main` includes the latest fetched `origin/main` and is three commits ahead. The working tree contains pre-existing source, deployment, and documentation changes; no push has been made. Preserve the complete working tree. Pushing still requires the user's explicit approval.
- The merged API and Chat call the same `execute_operational_analysis` facade, which delegates calculations to the existing typed domain tools. No application caller of `app/services/analytics/operational.py` was found in the current tree. Preserve the teammate's implementation; do not report the old unreferenced module as an active competing path.
- Migration 014 event pairing and the operational event vocabulary are separate additive migrations and were both applied by the disposable integration runner. `offline_start`/`offline_end` are deliberately unclassified and are not guessed to be camera or network outages; explicit camera/network transitions remain the eligible availability pairs.
- The reference connector is synthetic. No commercial BMS vendor or protocol implementation has been authorized.
- The setup screen currently tests connectivity only. Browser source registration, mapping review/approval, initial sync, and visible per-source sync status remain to be completed. The CLI can provision sources and mappings; the connector runner can sync outside the browser. That is not the promised customer self-service journey.
- An isolated disposable verification run on 29 November 2026 passed connection check, synced 11/11 synthetic events with 0 rejected, passed G1 API/Chat acceptance 3/3, and passed focused connector/canonical-facade/Chat unit checks 31/31. The test stack and its database volume were removed. These results were run against a working-tree Docker build and are not commit-pinned, full-regression, production qualification, or independent QA.
- On 1 December, the API image was built from the integrated working tree. `/health` and `/ready` returned HTTP 200, and migrations 012–017 were applied to the local Compose database. The unit suite reported 441 passed, 8 failed, and 1 skipped; six failures involve Windows line endings in shell scripts and two authorization tests expect a different analytics-call seam. This run is not commit-pinned, full regression, production qualification, or independent QA.

## 2. CEO direction, aligned

### Immediate assignment: G1 integration

Deliver one working Anzma AI Insight application. The customer journey must progress from a guided reference-source connection through ingestion to operational questions answered in Chat with evidence. Use one deterministic calculation path across API and Chat, preserve existing dashboard/incident behavior, and do not add competing analytics, a replacement frontend, or predictive-maintenance work.

G1 is a reusable product flow across supported connector categories, not a reference-connector-only feature. The synthetic REST connector is the current contract example; BMS is the first real pilot category, not a platform restriction. The customer path is to select a connector/capability, enter protected connection details, test access, register the source, review source-observed inventory and mappings, start synchronization, see durable status, and use resulting evidence in Chat.

**Identity and authorization direction agreed 30 November 2026:** use managed local accounts for the self-hosted product, behind a replaceable identity-provider boundary so OIDC/SSO can be added without changing product authorization. The shared deployment token is not a human identity or role. Implement least-privilege permissions scoped by building/site, system, and data category; enforce scope before data access across APIs, Chat tools, dashboards, reports, and alerts. Use the prototype personas—Maintenance Engineer, Operations Manager, Operation Team, Executive, and Administrator—plus Security Administrator, Security Guard, and Integration Administrator. Anzma Support Engineer is a separate vendor-side role in the support control plane. Keep connector service identities separate and ingest-only. Personnel data remains disabled unless separately approved. Protect repeat-use connector credentials with deployment-key encryption outside the database, never return secret values, and audit privileged changes.

**Connected support requirement agreed 30 November 2026 (user direction, separate from CEO source promises):** build the Anzma Support Control Plane and customer-facing **Help from Anzma** case window. G1 includes the MVP: customer case intake/history, configurable engineer-authored question forms, email notification to Anzma engineers, meeting requests, and privacy-bounded operational health/error reporting. Later qualification includes customer-reviewed diagnostic bundles, case-scoped/time-limited/revocable support sessions, and signed policy-controlled updates with health checks and rollback. Email is notification, not the system of record. The support service and email delivery are not implemented yet. See [SUPPORT_OPERATIONS_AND_REMOTE_MANAGEMENT.md](SUPPORT_OPERATIONS_AND_REMOTE_MANAGEMENT.md).

### BMS is the first real system category

Prepare BMS connector qualification requirements for BACnet/IP, OPC UA and available REST interfaces in parallel with G1. The first pilot focus is HVAC equipment, temperatures, setpoints, alarms, operating status, availability and energy where a selected BMS actually exposes them. Do not assume any category or historical access exists.

The immediate deliverable is a concise BMS pilot-readiness checklist. Actual vendor/protocol implementation starts only after a suitable BMS platform and access environment are confirmed and integration is authorized. The outcome must be a reusable self-service connector pattern, not a customer-specific application.

### Platform health

The API exposes `/health` and `/ready`, and the Compose API container checks database readiness. This deployment does not export application metrics to a separate time-series service. Any future monitoring requirement needs its own approved scope and deployment decision.

## 3. G0–G5 execution plan

| Gate | Team work and deliverables | Exit evidence |
|---|---|---|
| **G0 — Production baseline and decisions (reopened)** | Confirm current repository/source-of-truth, separate local commits and working-tree deltas, build the exact tree, and assemble commit-specific baseline evidence. Reconcile product blueprint requirements with the proposed v0.2 engineering standard. Keep persistent customer data isolated from verification. | Clean reviewed baseline commit; reproducible build and regression; approved/proposed/open decisions marked separately; no product acceptance inferred from local smoke tests. |
| **G1 — Product guided connection, operational Chat, and Help from Anzma MVP** | Keep the existing canonical analytics path. Complete a connector-agnostic browser flow for source registration, source-observed inventory, human-approved mapping, initial sync, visible recovery/status, and evidence-backed questions. Implement managed identities, the prototype-based role model plus security and integration roles, and building/system/data-category scope enforcement across product surfaces. Protect connector credentials before exposing configuration. Deliver Help from Anzma MVP: configurable engineer-authored question forms, customer-submitted support cases and history, email notifications to Anzma engineers, meeting requests, and privacy-bounded operational error reporting. The reference REST connector proves the shared flow; do not hard-code product behavior to it. | A customer-like user with an assigned role completes only permitted workflows without code/SQL edits; out-of-scope access is denied before query execution; API and Chat share results; a support case can be submitted, tracked, and notified without prohibited data; negative, security, restart/recovery, completeness, and browser checks pass at one immutable commit. Current component evidence does not close G1. |
| **G2 — Discovery and semantic mapping** | Add source capability, equipment and point discovery; show supported, unsupported, empty and uncertain states; propose rule-first mappings with evidence/confidence and require human approval. Qualify the reusable BMS connector boundary for BACnet/IP, OPC UA and REST. | Inventory and mapping fixtures reconcile to source data; approved mappings persist with audit; capability limits are visible; no actual vendor integration before platform/access confirmation and authorization. |
| **G3 — KPI activation and evidence** | Add a KPI catalog with ready/needs-input/unavailable states. Enable the BMS pilot KPIs only where data, history, permissions and quality allow. Keep maintenance candidates clearly labeled and scores unavailable when coverage or formula approval is missing. | Deterministic results reconcile to raw records, include evidence and coverage limits, and return blocked/unknown rather than inventing missing values. |
| **G4 — Shared experiences** | Make Chat, dashboards, reports and live alert investigation reuse authorized analytical results and evidence. Complete result snapshots, report export, saved dashboards, alert IDs/replay/reconnect and embedded chat controls. | The same authorized result and evidence appear consistently across surfaces; replay, scope and embed security cases pass. |
| **G5 — Release qualification** | Qualify signed updates, customer approval policy, backup/rollback, and the Anzma support control plane. Complete fresh install, upgrade, backup/restore, resource/performance, security, privacy and recovery checks; prepare demo, limitations and handover; obtain independent QA. | Reproducible release candidate on a second environment; the complete stack meets the approved measured hardware profile; support access and updates are scoped, auditable, and recoverable; independent QA and commit-specific evidence recorded. |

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

## 5. Product alignment and shared risks

- **Universal product, first pilot category:** build one reusable connector and canonical-data platform. BMS is first for real-system qualification, not a restriction of the platform to BMS. Prepare BACnet/IP, OPC UA and REST readiness; do not claim vendor support or data history before qualification.
- **Visuals are concepts, not product evidence:** keep the four supplied images as design references. The written blueprint supports one server/VM/cloud deployment with browser access and optional authorized embedding. The client-PC installer, “no engineering support,” SaaS/black-box hosting, 2-minute setup and universal plug-and-play claims are not verified or approved. Work orders/control actions and prediction are outside read-only v0.2; sample KPI values are placeholders. Standardize the product name as Anzma AI Insight; distinguish Anzma Core as platform terminology only after brand approval.
- **Source documents differ in status:** the “4 Visuals” self-service blueprint is the primary product reference and adds section 12 to the overlapping integration blueprint. The detailed engineering architecture is marked proposed for CEO approval. Use its technical guidance where compatible, but do not label every proposed detail as a CEO decision.
- **Shared analytics:** API and Chat currently use the canonical facade. Keep all further consumers (dashboard/report/alerts) on the same result contract; the legacy presentation module is not an active calculation path in the current code tree.
- **Identity, secrets and wizard:** current deployed authorization still uses a shared token and does not establish named users or scoped roles. The working tree now contains the accepted customer-role catalogue; additive account, grant, session and authorization-audit schema; local password/session primitives; managed sign-in with CSRF and login throttling; one-time bootstrap; scoped user creation/grant replacement/deactivation; and a route-level policy for the deterministic analytics API. That analytics route requires a named building and checks permission, system and data category before calling the analysis service. Other product APIs, Chat, dashboards, alerts, incidents, reports and connector operations remain gated in managed-auth mode until their own query scopes are enforced. Managed-auth remains off; migrations 012–017 have been applied to the current local database. The connection check remains transient, repeat-sync secret handling is missing, source registration/mapping rely on CLI, sync uses a separate runner, and the wizard does not orchestrate these stages or show durable status. Do not enable personnel queries; audit all privileged changes.
- **Data limits:** ingestion records page diagnostics, but source-history completeness is not yet a durable, queryable contract for analytics. Do not present partial stored records as complete history.
- **Platform health:** application liveness/readiness checks are present; no separate metrics collection or time-series storage service is included.
- **Connected support:** user-approved capability. The agreed product includes Help from Anzma, configurable engineer-authored intake forms, support cases and email notifications, meeting requests, privacy-bounded event reporting, case-scoped vendor support access, and signed updates. The customer-side sender, case UI, control plane, and email delivery are not implemented; no support event is yet being delivered to Anzma.
- **Independent QA and production language:** implementation and self-run checks are not independent qualification. Do not call the product production-ready until clean install/upgrade, backup/restore, security, recovery, measured sizing, independent review and approved release evidence pass.

## 6. Immediate team sequence

1. Reconcile the current local/remote Git state and the uncommitted API delta; select the exact baseline revision without pushing.
2. Rebuild and run the agreed regression in a named disposable environment; record results and limitations at that revision. Keep the already-running `anzma-core` database untouched.
3. Update the traceability matrix against every written product promise, every visual claim and each current product surface; classify each as implemented, partial, missing, unsupported or unverified.
4. Continue G1 from the current integration point: managed identities and full scoped role authorization across product surfaces, protected connector secret lifecycle, then connector-agnostic customer setup, reviewable mapping, initial sync and durable sync status.
5. Prepare BMS readiness for BACnet/IP, OPC UA and REST; wait for identified vendor/site access before real protocol work.
7. Implement the connected-support event sender and Anzma Support Engineer control plane, then qualify consent, privacy filtering, revocation, signed updates and rollback. Until the endpoint exists, do not claim that customer events reach Anzma.
8. Close G1 only after a customer-like end-to-end run, security/recovery cases and immutable commit evidence. Continue no later product gate by implication.

All ownership in this plan is by team workstream and review role. No individual is credited for deliverables here. The CEO retains product and customer-policy decisions; the engineering team owns implementation choices within those approved boundaries.
