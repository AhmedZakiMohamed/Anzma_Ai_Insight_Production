# Work order: Start the React + TypeScript console (Slice 1: shell, sign-in, one read-only view)

Date: 2026-12-08   Status: **APPROVED** by Amr (owner), 2026-12-08
Drafted by: work-organizer. Run with the `orchestrate` skill: one step at a time, each audited, owner says go before the next.
Branch: `console/slice1` (created from `review/wip-layer-fixes-2026-12-07`, which holds the H1–H6 fixes; neither is pushed or merged).

Sources read by the organizer: `CLAUDE.md`, `docs/AGENTS.md`, `docs/product_reference/README.md`, v0.2 Engineering Architecture `.md` (§6, §9, §11, §12, §14, §15, §16, §17, §19 A11/A12), `docs/DELIVERY_ROADMAP.md`, `docs/ARCHITECTURE_DECISION_REGISTER.md`, `KNOWN_ISSUES.md`, `docs/reviews/WIP_LAYER_REVIEW_2026-12-07.md`, `docs/v02/G1_FIRST_SLICE.md` (top), the agent roster, and code around auth, mounts, RBAC and CORS. The two Promise `.docx` blueprints were not opened (Step 1 covers them).

## Owner decisions (answers to the organizer's questions)

| # | Question | Decision |
|---|---|---|
| 1 | Base branch | New branch `console/slice1` from `review/wip-layer-fixes-2026-12-07` |
| 2 | Route | Console at `/console`; legacy `/dashboard`, `/setup`, `/static` untouched in this slice |
| 3 | Slice 1 scope | (A): app shell, sign-in/sign-out, "my access" page from `/auth/me`, **one** read-only view rendering a typed-analytics result envelope from `POST /api/v1/analytics/execute` |
| 4 | Sign-in model | Live 017 cookie session only (`POST /auth/login`, HttpOnly SameSite=Strict cookie); no token in localStorage/sessionStorage; legacy bearer `auth.js` not reused. D1 still open: rework possible if D1 picks the 016 model |
| 5 | Packaging | (a) FastAPI serves a locally built `frontend/console/dist`; no Docker change; `dist/` not committed. Node build stage (b) in Slice 2 |
| 6 | New dependencies | Approved with committed lockfile: react, react-dom, vite, typescript, @tanstack/react-query; dev-only: openapi-typescript, vitest, @testing-library/react, eslint. ECharts, React-Grid-Layout, router later when needed |
| 7 | Language / name | English only; working name "Anzma AI Insight" (ADR-10 open) |
| 8 | Customer walkthrough | Include Step 7 |

## Owner decisions after Step 1 (2026-12-08, accepted as recommended)

| # | Topic | Decision |
|---|---|---|
| S1-1 | CEO approval (C1) | Proceed on the proposed v0.2 direction; record Slice 1 as "not yet CEO-approved" |
| S1-2 | Brand (C2, ADR-10) | Header "Anzma AI Insight" only; no Anzma Core / ModuBox / WorkInsight / Core Solution; no logo from the visuals |
| S1-3 | Gate mapping (C3) | Report Slice 1 as gate-independent UI groundwork |
| S1-4 | Identity (C4, D1, ADR-04) | Console uses the 017 cookie sign-in; rework accepted if D1 picks 016; all auth calls in one client module |
| S1-5 | Result wording (C5, ADR-07) | No "verified", "validated", "approved" (or AI wording) on results until ADR-07 is decided |
| S1-6 | Result contract gaps (C6, P3) | Render as disclosed limitations: "Parameters used" (no "authorized scope" label) and "Run reference (not saved)"; API fix is out of this slice |
| S1-7 | Building selection (C7) | Free-text building code field in Slice 1; proper picker in Slice 2 |
| S1-8 | Synthetic data (C8) | Show a fixed notice "data may come from the synthetic reference source" in non-production builds |
| S1-9 | "My access" (H3 union) | Labels "Permissions (all roles combined)" / "Scopes (all roles combined)" plus a note that the server checks each action; no permission-by-scope matrix; no API change |

Step 1 label rules (binding on Steps 2–7): see the Step 1 report's allowed/forbidden lists — forbidden include "live/real-time/now/current", "complete" except as the raw result field, "SaaS", "plug-and-play", "AI-verified/approved", personnel wording, "Likely cause/Create Work Order/Acknowledge", "saved/snapshot" for result_id, install/secure/enterprise marketing claims, and any figure copied from the visuals. Shell shows only built pages (no "coming soon" items). Timestamps show an explicit time zone. Accessibility basics (keyboard, focus, contrast) are in scope (Arch §11 L191).

## Steps

| # | Agent | Task (one deliverable) | Inputs | Done when (checkable) | Checked by | Depends on | Status |
|---|---|---|---|---|---|---|---|
| 1 | spec-guardian | Scope-check report for Console Slice 1 as defined above (report in chat, no file) | Owner decisions; v0.2 .md §6, §9, §11, §14, §17; both Promise .docx blueprints; DELIVERY_ROADMAP.md; ARCHITECTURE_DECISION_REGISTER.md (ADR-04, ADR-05, ADR-10); review report P1–P7, D1–D4 | Report (a) confirms/rejects each slice item against a cited source line; (b) lists allowed/forbidden UI labels and claims (no "live", "complete", "SaaS", "plug-and-play", personnel wording; example figures stay placeholders); (c) names which P1–P7/D1–D4 the slice touches and how to avoid them; (d) lists source conflicts as owner questions | owner reads report | Owner decisions | ACCEPTED |
| 2 | console-engineer | Design note `docs/v02/CONSOLE_SLICE1_DESIGN.md` (doc only, no code) | Step 1 report; owner decisions; app/main.py L61-150, L279-300; app/api/auth_api.py L484-552; app/api/analytics_api.py; app/domain/rbac.py L131-152; app/security.py L180-221 | Covers: `frontend/console/` layout; pinned tool versions; dev via Vite proxy to a disposable Core on a host port 18000–19999 (CORS not widened); cookie-only sign-in, no browser token storage; typed client from `/openapi.json`; page list; each endpoint with its RBAC permission; 401/403/422/503 handling; test plan with exact commands; packaging (a); explicit "not in slice" list. Every claim about current code cites file:line | work-auditor + security-reviewer, then owner approves | 1 | PENDING (started, stopped by owner before any output) |
| 3 | console-engineer | Scaffold `frontend/console/`: shell, sign-in, sign-out, "my access" page | Approved Step 2 design | `npm ci`, `npm run typecheck`, `npm run lint`, `npm test`, `npm run build` pass (outputs pasted); lockfile present; sign-in posts `/auth/login`; "my access" renders `/auth/me` (name, roles, permissions, scopes); sign-out calls `/auth/logout`; 401 returns to sign-in; grep shows no localStorage/sessionStorage for credentials; `dist/` git-ignored; diff limited to `frontend/console/` and .gitignore | work-auditor + security-reviewer | 2 | PENDING |
| 4 | software-engineer | Serve the built console from Core at `/console` (fallback to its index for `/console/*` only) | Step 3 output; approved design; app/main.py; tests/unit/test_rbac.py, test_auth_authenticator.py | Unit tests prove: `/console` and assets load without credentials; every operational API route still 401 without cookie; missing `dist/` gives a clear non-500 response; `/dashboard`, `/setup`, `/static` unchanged; `test_every_registered_operational_route_has_a_policy` passes; only console shell paths added to the public set; no Docker change | work-auditor + security-reviewer | 3 | PENDING |
| 5 | console-engineer | Read-only "Analysis result" view: pick `doors.after_hours` or `devices.offline_frequency`, dates, optional building; call `POST /api/v1/analytics/execute`; render the envelope | Steps 3–4; approved design; Step 1 labels | Columns/rows rendered exactly from the response (no browser recomputation); shows data_as_of/generated_at, complete/quality, limitations, evidence refs, scope; distinct 403/422/503 messages; `result_id` not presented as a saved snapshot (P3); component tests use a captured real envelope fixture; typecheck/lint/test/build pass | work-auditor + analytics-verifier + spec-guardian (labels) | 4 | PENDING |
| 6 | qa-gatekeeper | Independent QA record on a disposable compose project (`-p anzma-console-s1-20261208`, host ports 18000–19999; never anzma-core/anzma-insight) | Steps 3–5; approved design; review report §1 baseline (21 known Windows-only unit failures) | PASS/FAIL/BLOCKED per check with base commit and diff hash: fresh migrate + start; console build; `/console` loads; sign-in as full-scope and as system-restricted user; "my access" matches raw `/auth/me`; analysis table equals raw API JSON; user without `analytics.run` gets 403 in UI; sign-out invalidates session; legacy `/dashboard` still loads; Python unit + console tests run; stack removed afterwards | work-auditor | 5 | PENDING |
| 7 | customer-tester | Persona walkthrough: building operator restricted to one site/system uses the console (Playwright) on the Step 6 stack | Step 6 record; Step 1 allowed claims | Report per persona task (sign in, check own access, run one analysis, read limitations, sign out): what happened, screenshots, every promise-vs-behaviour gap; no code edits | owner reads report + work-auditor | 6 | PENDING |
| 8 | plan-keeper | Status update: record Slice 1 as proposed / implemented / verified / still limited (kept separate); team ADR entry for console engineering choices (v0.2 §21) | Steps 1–7; DELIVERY_ROADMAP.md; ARCHITECTURE_DECISION_REGISTER.md or docs/v02/ | Docs state only what Step 6 verified; open items carried to Slice 2 (Docker stage, dashboards, alerts, CSRF); stale CLAUDE.md line listed for the owner, not edited without OK | work-auditor | 6, 7 | PENDING |

Standing rules for every step: no commit, push or merge without the owner's OK; Docker only in disposable projects with explicit `-p` and host ports 18000–19999; never touch anzma-core or anzma-insight stacks; never edit the PowerPoint. Committing the accepted slice is an owner decision after Step 6/8.

## Not in this work order
Dashboards (React-Grid-Layout, `/api/v1/dashboard/*`), charts (ECharts), alert center (Socket.IO), reports, embedded chat / chat in console (also blocked by P1/P2), setup wizard (blocked by D2/D3), overview and equipment-health pages (blocked by P2/P3/P4/P6), fixing P1–P7 or deciding D1–D4, CSRF tokens (no mutations beyond login/logout), retiring the legacy dashboard. Agents not needed: connector-engineer, iot-engineer, ai-engineer, chat-orchestrator.

## Risks / gaps noticed
- Base branch is unpushed/unmerged and contains the previously unreviewed WIP layer.
- D1 open: console sign-in follows whichever identity model wins.
- No CSRF token; only SameSite=Strict. Future console mutations wait for a CSRF decision.
- P3: `result_id` is random per call; never cache by it or present it as saved.
- Analytics semantics not yet formally approved (G1_FIRST_SLICE.md; ADR-07 open): show limitations, never "approved".
- `/docs` and `/openapi.json` are public; the slice must not widen what is public.
- No Node stage in Docker, Python base image unpinned: clean-install proof (A12) waits for Slice 2.
- No CI; checks run locally and through QA.
- Stale docs: DELIVERY_ROADMAP.md baseline (29 Nov), CLAUDE.md "React console does not exist yet", decision register ADR-13 mention / orphan paragraph after ADR-12, review report "uncommitted" wording for H1–H6.
- Invite/reset links still point to legacy pages.

## Step log
| Step | Date | Result | Audit / notes |
|---|---|---|---|
| — | 2026-12-08 | Work order approved | — |
| 1 | 2026-12-08 | spec-guardian report delivered: all 7 slice items in scope; 9 owner decisions raised (C1–C8 + /auth/me labelling) | Main session spot-checked 5 code claims (rbac.py:111-121 union, canonical.py:132 random result_id, auth_api.py:529-530 cookie, auth_api.py:543-551 /auth/me shape, use_case.py:177-179 BUILDING_SCOPE_REQUIRED): all verified |
| 2 | 2026-12-08 | Started, then stopped on the owner's request before any file was written | No design file exists; resume from Step 2 when the owner says go (see docs/plans/HANDOVER_2026-12-08.md) |
