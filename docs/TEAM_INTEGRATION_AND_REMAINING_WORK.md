# Team Integration and Remaining Work

**Prepared:** 29 November 2026  
**Purpose:** Track the combined integration and analytics/identity work against the CEO/product requirements. The current integration candidate combines both Git histories; it is not yet a verified customer-ready release.

## Current source-of-truth snapshots

| Work line | Snapshot | Current state |
|---|---|---|
| Integration candidate | Branch `codex/integration-main-with-g1`, based on `origin/main` at `5f41b47` and merged with project branch commit `1a33552` | Contains both workstreams and the team planning documents. Publish to `main` after this merge review; combined runtime verification remains pending. |
| Source project branch | GitHub branch `codex/g1-working-tree-2026-11-26`, commit `1a33552` | Preserved as the source branch until the integrated commit is confirmed on `main`. |

Both source histories descend from `58511df` and are now combined in the integration candidate. The direct Compose and change-coordination overlaps have been reconciled while preserving both workstreams. Conceptual overlap remains in analytics implementations and event semantics and must be verified and unified in the next work.

## Combined progress by workstream

| Workstream | Integration branch | Analytics and identity workstream on `main` | Combined status and remaining work |
|---|---|---|---|
| Product plan and CEO alignment | Product charter, architecture, roadmap, traceability, G0/G1 handovers, copied CEO blueprints/architecture reference and supplied visuals. | Canonical semantics and analytics ADR material, architecture alternatives and decision records. | The working plan now connects the promise to requirements and gates. ADR-01 through ADR-13 in the integration branch's register remain open; proposals must not be described as CEO-approved. |
| Connector and ingestion boundary | Vendor-neutral SDK contracts, synthetic reference REST service/connector, manifest, Core ingestion 1.0 path, retry/pagination checks, local SQLite checkpoint/outbox and guided connection-test preview. | Identity module and PostgreSQL adapter for source/building/asset lookup; source-scoped external ID mapping and administrative CLI reuse. | Strong foundations on both sides. Connect the reference connector/onboarding path to the shared identity layer. There is still only one synthetic connector, no named vendor/version qualification, no full connector catalog/discovery, and no universal plug-and-play evidence. |
| Canonical data semantics | Reference adapter distinguishes physical `door_opened` from `access_granted`, and explicit offline transitions from silence. | Event catalogue classes, outage classification and recovery pairing; golden fixtures for event meaning, boundaries, duplicates, DST, flapping, coverage gaps and unresolved outages. | The same meanings need one canonical vocabulary and one agreed fixture set. Decide how generic reference `OFFLINE_START/END` map to the catalogue's `FAULT_OPEN/FAULT_CLOSE` plus `outage_class='AVAILABILITY'` model. Never infer offline state from missing telemetry or silence. |
| Deterministic analytics | Two service-level analyses and direct typed API/chat routing: `doors.after_hours` and `devices.offline_frequency`; cited results report coverage as unknown where that is the evidence. | ToolSpec/Envelope/registry foundation and three deterministic tool modules: after-hours doors, offline frequency and maintenance candidates; evidence resolution and numeric-integrity guards. | The tools exist in both work lines, with overlapping implementations. `DEFAULT_REGISTRY` on `main` is explicitly empty and its handover says the new tools/guards are not called by active Chat. Choose one execution contract, register the tools once, and route API/chat through it; avoid maintaining two different calculations for the same KPI. |
| Maintenance prioritization | Current G1 slice does not provide this KPI. | `maintenance.candidates` is implemented as a deterministic proposal with transparent factors, limitations and evidence handling. | Scoring weights/policy remain provisional and need a named business/data owner approval. Trusted event and telemetry coverage is not yet configured; the tool withholds scores when coverage is unknown/partial. It is not diagnosis or failure prediction and must not create work orders. |
| Evidence, AI and chat | Existing chat returns structured analysis/evidence and the dashboard widget renders results. Synthetic connected-chat checks passed 3/3; the full reference ingestion check accepted 8/8 events. | Evidence-to-record validation, same-building/bounds checks, numeric-integrity validation, limitation envelopes and an answer-guard seam. | Wire the evidence and numeric guards into the actual registry→Chat path. The source handover says the tool registry is empty and the guard has no active Chat caller. Keep model output from changing numeric results or inventing citations/actions. |
| Identity and authorization | Ingestion uses source credentials and mappings; the setup preview uses the current shared operator token. | Source/building/asset identity mapping with idempotency and conflict protection, plus SQL analytics authorization tests. No person identity layer was implemented. | The identity mapping is a useful source/asset foundation, not user/role authorization. App auth is still a shared bearer token; roles, tenant/building authorization and personnel-query policy remain a product/security gate. Direct-SQL reassignment constraints and vendor building-ID mapping remain open. |
| Customer setup and operations UX | `/setup` supports an authenticated, allowlisted, reference-only connection test. It does not store credentials or create a Core source. Dashboard, chat, alert work and deployment-sizing decks are in the branch. | Analytics result envelopes and identity CLI groundwork; architecture study describes deployment alternatives. | The wizard still needs a chosen launch profile, named connector catalog and scoped administrator. Source registration, protected configuration, discovery, semantic mapping approval and initial sync are absent from this preview (discovery/mapping are planned for G2). The deployment decks are proposals, not measured sizing or an approved hosting decision. |
| Reports, snapshots and release | Current dashboard/chat/alert foundations and a G1 checkpoint replay proof. | Analytics result/evidence foundations, but no active shared registry path. | Persisted `result_id` snapshots, report export, saved dashboards, full alert replay/reconnect/embedded chat qualification, clean install/upgrade/backup, measured sizing and independent release QA remain. Some are G3–G5, not reasons to expand the current G1 scope without approval. |

## G1 evidence already available

- The pushed connector branch's disposable integration path accepted **8/8** synthetic events, rejected **0**, and the connected-chat checks passed **3/3**.
- The checkpoint test simulated loss of Core's successful response; the connector replayed the exact batch, leaving one stored ingestion batch and eight unique events; a completed-range rerun skipped.
- The reference setup endpoint passed a focused isolated smoke check for an approved origin, bad credentials, origin denial, and secret redaction.
- The supplied work summary reports **282 unit tests passed**, then additional identity unit and PostgreSQL integration checks. The `docs/TASK7_HANDOVER.md` on `main` records different named suite totals and earlier timezone-fixture failures that were subsequently corrected. These are run-specific reports, not one combined run on the merged candidate. Re-run and record the exact suite against the integration commit.
- No independent QA has certified the combined system. The current code and test evidence are tied to separate branch snapshots, not one immutable integration commit.

## Integration risks to resolve first

1. **Migration 014 overlap:** both `014_event_catalogue_pairing.sql` and `014_operational_analysis_events.sql` are present. The migration runner sorts by filename, so the catalogue migration precedes the operational event migration; both have distinct ledger names. The connector's explicit `offline_start`/`offline_end` events serve the G1 service path but are not yet mapped to the catalogue's `FAULT_OPEN`/`FAULT_CLOSE` plus `outage_class='AVAILABILITY'` model used by the catalogue analytics. Verify empty install and supported upgrade, then agree one canonical mapping. Do not rename or remove either migration without checking the applied ledger and fixtures.
2. **Canonical outage vocabulary:** the feature connector currently emits generic `offline_start`/`offline_end`; the catalogue-driven tool accepts classified availability open/close events such as `link_down/up` or `camera_offline/online`. Agree a source-independent canonical model and map each vendor-specific event explicitly; retain “unknown/incomplete” when the evidence cannot establish availability.
3. **Duplicate analytics paths:** service-level branch implementations and tool-registry implementations overlap. Select the ToolSpec/Envelope contract as the proposed shared execution boundary, then adapt the API/chat to it and retire or wrap duplicate calculation paths only after parity tests pass.
4. **Evidence guard is not runtime wiring:** evidence/numeric-integrity modules are not enough by themselves; the active tool call and final answer path must invoke them, with negative tests for altered numbers, cross-building evidence, unsupported causality and unauthorized actions.
5. **Branch and Compose merge:** the named integration candidate combines project branch `1a33552` with `origin/main` `5f41b47`; the Compose merge is automatic and the change-coordination conflict is resolved with both workstreams retained. Review the candidate, then publish it as a normal merge to `main`; do not force-push.
6. **Verification reports differ in scope:** keep the supplied 282-test report and the named Task 7/8 suite reports separate until the team reconciles commands, fixture versions, commit and final outcome. A full passing claim requires one rerun on the integration commit.

## Recommended team sequence and ownership

| Step | Lead | Pair/reviewer | Deliverable / exit condition |
|---|---|---|---|
| 1. Prepare the integration branch from current `main`, bring in project branch `1a33552`, and resolve conflicts without dropping work. | Platform integration team | Analytics/data team | Candidate contains both workstreams; review the merge commit and confirm clean status before publishing. |
| 2. Reconcile event catalogue, migration sequence, adapter mapping and golden fixtures. | Analytics/data semantics lead | Connector/integration lead | One approved canonical vocabulary; idempotent migration/upgrade; every fixture reconciles to raw events. |
| 3. Make ToolSpec/Envelope the one analytics execution contract; register the three tools and route API/Chat through it. | Analytics/tooling lead + API/AI orchestration lead | Security/data reviewer | No duplicated analytics result path; same typed and chat outputs/evidence; guard invoked on every answer. Maintenance scores withheld until policy/coverage approved. |
| 4. Connect source/asset identity and connector onboarding. | SDK/connector/setup lead | Analytics mapping lead + customer IT | Named pilot source, scoped read-only access, no direct customer code/SQL edits, diagnostics and supported mapping path. |
| 5. Apply approved business/privacy constraints to the product and finish technical security design. | Platform/security engineering team | Customer IT and named data/privacy owner | Scoped integration-admin authorization, secret-storage mechanism, audit trail and retention controls are implemented to the approved policy; open business policy items have a named approver. |
| 6. Run one acceptance suite on the integration candidate. | Independent QA lead (not an implementer) | Connector, analytics and platform teams | Fresh DB/install and upgrade; unit + PostgreSQL + HTTP/chat/connector tests; security/negative/recovery checks; commit-specific report. Independent QA is a release gate, not self-attested. |

## Team-owned engineering decisions

The team owns the implementation decisions and should resolve them in the integration branch without asking the CEO to choose code-level details:

- Branch/merge strategy, conflict resolution, migration file ordering/naming, test fixtures, SDK/API contracts, identity adapter boundaries, ToolSpec/Envelope registry wiring, and which existing calculation path becomes canonical.
- How to implement scoped roles, credential storage, audit logging, SSRF/endpoint restrictions, retry/recovery, deployment packaging, monitoring, and acceptance automation within the approved customer/security policies.
- Who leads each code review, how evidence is recorded, and which independent QA resource verifies the candidate.

Record these in code review and the internal ADR/decision log; surface only material product impact, customer risk, or cost to the CEO.

## Business/product input needed before customer claims

Keep CEO input to decisions that set customer promises or business policy: (1) which pilot site and source/vendor/version the team should qualify, and who can arrange read-only access; (2) which deployment/operator model and connector support tier the company intends to offer first; (3) which customer/data owner approves the allowed data categories, privacy/retention policy and role boundaries; (4) which operations/KPI outcomes matter first and who approves formulas such as maintenance prioritization; and (5) the intended AI authority and any public product claims. The engineering team converts those inputs into technical designs and tests. Record approved, deferred, and proposed items separately; keep personnel analytics, unsupported predictions, control actions, universal plug-and-play and unmeasured production sizing claims unavailable.

## Next team checkpoint

The immediate checkpoint is **branch integration plus the migration/event-vocabulary/analytics-contract decision**. Do not expand setup to save credentials or register customer sources until role scope and secret storage are agreed. Do not call the product gate passed until one integration commit passes the combined checks and the customer-facing scope is approved.
