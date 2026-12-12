# Phase 1 scope — CEO clarifications (2026-12-08)

**Status:** CEO decisions, given verbally through Amr on 2026-12-08 in a Claude Code chat. No written CEO source yet — get written confirmation when possible.
**Applies on top of:** `docs/product_reference/` (v0.2 Engineering Architecture `.md` = primary; the two Self-Service Blueprints; the four images).
**Where this widens the documents**, it is marked **[beyond docs]**. Those points widen the v0.2 document, which is still "PROPOSED for CEO approval" (Architecture §21).

## 1. What phase 1 is
- **Phase 1 production = the v0.2 release** in the Engineering Architecture.
- Before more building, we **check the existing code against the CEO's needs**. Earlier AI tools produced code that may not do what was asked (see `docs/reviews/WIP_LAYER_REVIEW_2026-12-07.md`).
- The system is built to scale. Later phases will be defined by the CEO.

## 2. The customer
- **A company** that uses Anzma and connects it to **its own vendors' systems**. Its estate may include **smart cities, smart buildings, IoT systems**, etc. **[beyond docs: smart cities]**
  - The docs say "buildings" (Blueprint §1, Image 1).
  - v0.2 excludes "enterprise-scale multi-tenant cloud" (Architecture §2).
- The customer has **its own team that configures the system during setup** (see §4).

## 3. Phase 1 goals (Amr's words, summarised)
1. **Build the system as black boxes.**
   - Separate, replaceable modules with clear contracts between them.
   - Matches "modular black-box" in Blueprint §2/§7, Architecture §3, and Images 1–3.
2. **A strong chatbot that answers only within the operational field.**
   - No opinions, nothing off-topic.
   - Consistent with Architecture §10 (approved tools only, "insufficient data" when missing) and Blueprint §1 ("not an unrestricted general-purpose chatbot").
3. **A smooth, friendly user experience** with the customer customisation in §4.
4. **Easy, professional to scale** into later phases.
   - Versioned contracts.
   - Modules added without rebuilding the Core (Blueprint §7).
5. **Connect to a real BMS** — see §5.

## 4. Customer customisation (all in phase 1)
| # | What the customer's team configures | Status vs docs |
|---|---|---|
| C1 | **Their own KPIs**: they define them, not only pick from a list | **[beyond docs]** Blueprint §3/§5 only has selecting from a KPI catalogue; Architecture §8 has 3 fixed analyses |
| C2 | **Their own roles** | **[beyond docs]** Architecture §14 only requires role + building + system + data-category checks |
| C3 | **The permissions of each role** | **[beyond docs]** as C2 |
| C4 | **Which system services/modules are on**: chat, reports, dashboards, alerts | Partly in Blueprint §7 (modules) |
| C5 | **How incidents are presented**: when an alert fires, delay/thresholds, message wording, delivery channels | **[beyond docs]** v0.2 excludes scheduled email distribution (Architecture §2) |

### Design constraints that still hold (from the CEO docs)
- **Customer-defined KPIs must stay deterministic** (Architecture §8, §10):
  - Build them in a **guided KPI builder** limited to approved data and operations (e.g. count, sum, average, duration, thresholds, time windows, grouping).
  - **Never** free SQL, and **never** AI-written formulas.
  - Each KPI declares its required inputs and says "cannot compute" when they are missing (Blueprint §5).
- **Read-only toward vendor systems.** No control actions (Architecture §14, Blueprint §7).
- **Custom roles affect review items D1/D2** (one identity system, one permission model). Design them for customer-defined roles. Paused console Slice 1 (sign-in, "My access") depends on this.

## 5. Real BMS connection
- **Schneider EcoStruxure Building Operation (EBO)** via our connector.
- **Timing (decided 2026-12-08, round 2): IN PHASE 1**, after our own system is settled.
  - This replaces the earlier same-day answer, "after v0.2".
  - This overrides Architecture §2, which lists "Native … Schneider integrations" as outside v0.2. **[beyond docs]**
- Amr will provide EBO access/details later. The approach will be discussed with Amr before any work.

## 5b. Decisions — round 2 (Amr, 2026-12-08, after the gap review `docs/reviews/CEO_ALIGNMENT_GAP_REVIEW_2026-12-08.md`)
| # | Decision |
|---|---|
| R2-1 | **Blueprint onboarding, discovery, mapping and KPI selection (BP §3/§8) are IN phase 1.** Which gate set is official (Arch G0–G4 vs BP G0–G5) is still open. **[beyond docs]** |
| R2-3 | **C5 incident presentation and delivery channels**, together with auth and the front-end customisation screens, are **owned by Amr's teammate**. Not part of this session's work unless reassigned. |
| R2-4 | **Real BMS (EBO) connection is IN phase 1** (see §5). |
| R2-5 | **Customers can create new permissions in their own admin interface**, without any change to our source code. The code defines the basic actions it can enforce; customers combine them, with scopes (buildings, systems, data categories, modules), into their own named permissions (approved, R3-3). |

## 5c. Decisions — round 3 (Amr, 2026-12-08)
| # | Decision |
|---|---|
| R3-1 | **Source of these requirements:** this note summarises meetings with the CEO; CEO emails also exist. Recommended: save the relevant emails, or links to them, in `docs/product_reference/` (not done yet). |
| R3-2 | **One installation per customer company** (single-tenant; current design). All of a customer's sites live in its own installation. No multi-tenant work in phase 1. |
| R3-3 | **Identity/permissions (D1/D2):** keep the live model (`users` + `user_sessions`, `rbac.py`, rules in the DB). Extend it with customer-made permissions (R2-5), a data-category scope and a personnel gate. Fix M5 and the test-connection crash. Remove `authorization.py`, the unused `app_users` (016) tables, and the separate `tool_runner` check. |
| R3-4 | **Maintenance score:** Ahmed proposes the formula; the CEO approves the default; later, customers tune weights in their KPI screens with the approval recorded. Stays locked until approved. |
| R3-5 | **Before any demo:** remove the legacy `/ask` route and the `chat_facts` path. Their questions go through checked tools or get a clear out-of-scope reply. |
| R3-6 | **Gate set:** one merged list, using Blueprint G0–G5 as the steps, with the Architecture acceptance tests (A01–A12) attached to each gate. |
| R3-7 | **Owner of auth, front-end customisation screens and alert channels (C5): Ahmed** (teammate). |
| R3-8 | **First work item:** restructure the code into black boxes (DB, Model, Connector, Analytics, …) that talk only through API blocks (e.g. "A-DB"), so one box can be replaced without editing the rest. Amr has started this; the first step is an audit of that structure. |
| R3-10 | **Box design confirmed:**<br>• every box gets its own API box (A-DB, A-Model, A-Analytics, A-Chat, A-Identity, A-Ingest, A-Alerts, A-Dashboard, …);<br>• every other layer calls only API boxes;<br>• every box is built fully to production level (contract, all code inside, tests, health/errors/logging/config, docs).<br>**Transport (option A):** direct code calls inside Core, REST/JSON over HTTPS for the front end and connectors, WebSocket only for live alerts. |
| R3-11 | **No separate Evidence/Result-Cache or query-gateway boxes.** Evidence + result cache live inside the Analytics box; the query gateway's scope enforcement lives in Identity & Access and its tool routing in Chat. (Departs from CEO §3/§4 box list; same functions, fewer boxes.) |
| R3-12 | **Connector runner is a separate process** (CEO §5). Only the Source Registry lives in Core, inside the Ingestion box. (Departs from CEO §15 folder layout `app/connectors/{registry,runner}`.) |
| R3-13 | **Read-only comparison of Ahmed's `e5eb86e` (origin/main) vs `console/slice1` comes first**, before any work on the Identity or Dashboards boxes. Merging needs Amr's OK. |
| R3-14 | **Both DB drivers stay** (psycopg 3 and psycopg2) behind the DB box during the restructure; consolidation is a later work order. |
| R3-15 | **Test setup:** pinned `requirements-dev.txt`, local git-ignored virtual environment; every DB test run sets PG* to a disposable stack on host ports 18000–19999; the hard-wired `25443` guard reads the port from the environment. |
| R3-16 | **Branch:** the box restructure runs on `boxes/structure`, created from `console/slice1` at `073d282`. Work order: `docs/plans/work-orders/2026-12-08-black-box-structure.md`. |
| R3-9 | **Clarified:** we are **not swapping any box now**. The work is to **develop the existing code into this box design**, with the same functionality, so each box has one API block and nothing reaches around it. Swapping a box later (e.g. a new database) is the payoff, not the task. Audit: `docs/reviews/BLACK_BOX_STRUCTURE_AUDIT_2026-12-08.md`. |

## 6. Open questions
1. **C5 delivery channels for phase 1:** owned by the teammate (R2-3); the channel list is still to be agreed with them.
2. ~~EBO timing~~: decided, IN phase 1 (R2-4).
5. **Gate set:** Arch G0–G4 or BP G0–G5, or a merged list?
6. ~~D1/D2 model choice, maintenance-policy approver, chat_facts and `/ask` removal~~: decided in §5c (R3-3, R3-4, R3-5). R3-5 done on 2026-12-09 (step 6 of `docs/plans/work-orders/2026-12-08-black-box-structure.md`).
3. **Written CEO confirmation** of §2–§4 items marked [beyond docs], since they widen the PROPOSED v0.2 document.
4. **Smart-city scale:** one customer company per installation with many sites, or several customers on one installation (multi-tenant)?

## 7. Agreed next step (not started)
Check the existing code against the CEO documents plus this note:
- `spec-guardian` for scope.
- Code review for what exists, what works, what is wrong and what is missing.
- `work-auditor` to verify the result.

Start only when Amr says go.
