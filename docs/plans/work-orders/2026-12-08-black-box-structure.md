# Work order: turn the existing Core into production black boxes with API boxes

Date: 2026-12-08 · **Status: APPROVED** (Amr, 2026-12-08) · Branch: `boxes/structure` (from `console/slice1` @ `073d282`)
Drafted by `work-organizer`; run with the `orchestrate` skill — one step at a time, each change step audited by `work-auditor`, owner says go before the next step.

Sources: `CLAUDE.md`, `docs/AGENTS.md`, `docs/plans/PHASE1_SCOPE_CEO_CLARIFICATIONS_2026-12-08.md` (§5c R3-1…R3-16), `docs/reviews/BLACK_BOX_STRUCTURE_AUDIT_2026-12-08.md`, `docs/reviews/CEO_ALIGNMENT_GAP_REVIEW_2026-12-08.md`, `docs/product_reference/Anzma_AI_Insight_v0_2_Engineering_Architecture.md` §3/§4/§5/§15.

## Goal
Owner: "finish now the code structure as boxes like we said". Develop the existing code into the box design without swapping any box (R3-9): every box gets one API box, every other layer calls only API boxes, every box is production level. Behaviour unchanged except the named fixes R3-5 (step 6) and R3-3 (step 12).

## Decisions in force (do not reopen)
- **R3-10 transport:** API boxes = in-process Python Protocols + one Container built in `main.py`. Front end and connectors use REST/JSON over HTTPS; Socket.IO only for live alerts; the Connector is a separate process.
- **R3-11:** no separate Evidence/Result-Cache or query-gateway boxes — evidence + result cache in Analytics; scope enforcement in Identity; tool routing in Chat.
- **R3-12:** connector runner = separate process under `connectors/`; only the Source Registry lives in Core (Ingestion box).
- **R3-13:** read-only comparison of Ahmed's `e5eb86e` first (step 0).
- **R3-14:** both DB drivers stay behind the DB box; consolidation later.
- **R3-15:** pinned `requirements-dev.txt`, git-ignored venv; PG* always set to a disposable stack on 18000–19999; the `25443` guard reads the port from the environment.
- **R3-16:** branch `boxes/structure`.
- **R3-3 / R3-7:** keep `users` + `user_sessions` + `rbac.py`; remove `authorization.py`, 016 `app_users` tables, the separate `tool_runner` check. Auth, front-end customisation and alert channels are Ahmed's — Identity steps only move/wrap and flag coordination with Ahmed.
- **R3-5:** remove `/ask` and `chat_facts`. **R3-2:** single tenant.
- **Boxes:** Config, DB (A-DB), Model (A-Model), Identity & Access, Ingestion (+ Source Registry), Connector (external), Analytics/KPI, Alerts & Incidents, Chat, Dashboards & Reports, UI/Console, App shell.
- **Box DoD** (every box step): (a) versioned contract (Protocol + `CONTRACT_VERSION`); (b) all the box's code inside its folder; (c) its entries removed from the import-guard allowlist; (d) contract tests pass against the real implementation and a fake; (e) characterisation results equal the step 1/4/5 baseline, unit pass/fail counts unchanged; (f) `health()`, typed errors mapped at the API edge, logger `anzma.<box>`, config only via Settings; (g) its section in `docs/BLACK_BOX_ARCHITECTURE.md` updated; (h) `graphify update .` run.

## Standing rules for every step
- No commit, push, merge, rebase or PR without the owner's OK.
- No connection to any existing database. Never 5432, 8000, 8080 or 11434. Test scripts must not fall back to default PG* values.
- A DB only as a disposable `docker compose -p <explicit name>` stack on host ports 18000–19999, removed afterwards. Never touch `anzma-core` / `anzma-insight` stacks.
- Never edit the PowerPoint. Use graphify before grepping; `graphify update .` after code changes.
- Behaviour unchanged except steps 6 and 12.

## Steps

| # | Agent | Task | Done when | Boundaries | Depends | Checked by | Status |
|---|---|---|---|---|---|---|---|
| 0 | security-reviewer | Read-only comparison of `e5eb86e` vs HEAD `073d282` (identity, dashboard, `main.py`, `security.py`, migrations 016–021) | Every differing file listed; each hunk classed H1–H6 fix / WIP-only / Ahmed-only; says whether `e5eb86e` has anything this branch lacks; impact note for steps 11, 12, 17 | `git diff/show` only | — | work-auditor; owner reads | ACCEPTED (audit 2026-12-08, see Log) |
| 1 | software-engineer | Runnable test commands + baseline: `docs/v02/TEST_COMMANDS.md`, `requirements-dev.txt` | Exact commands with outputs for unit suite and integration suite on `-p anzma-boxes-test` (all host ports in 18000–19999, PG* explicit); baseline counts with commit hash; skipped tests listed with reasons; stack removed | No app code changes; venv outside git | — | work-auditor | ACCEPTED (unit baseline only; see Log) |
| 2 | software-engineer | Design doc `docs/BLACK_BOX_ARCHITECTURE.md` | Box table; Protocol v1 signatures from existing functions only; folder layout; allowed import edges; Container shape; versioning; DoD conventions; every `app/` module mapped to one box; `/setup` test-connection design after step 19; departures from CEO §3/§4/§15 listed; old modular docs marked to be superseded; claims cite file:line | Doc only | 1 | work-auditor + spec-guardian; **owner approves** | **ACCEPTED** (owner 2026-12-08; decisions in design doc §12a) |
| 3 | software-engineer | Import-guard test `tests/unit/test_box_boundaries.py` with shrink-only allowlist | Passes on HEAD; a deliberate forbidden import makes it fail (shown, reverted); allowlist matches audit counts or explains differences | Test file only | 2 | work-auditor | PENDING |
| 1b | software-engineer | Documented integration test runner (in-container, PGHOST=db, per-gate databases) on a disposable stack | Trustworthy integration baseline recorded with commit hash | Tests/tooling only | 1 | work-auditor | NEEDS FIX (audit 2026-12-09: FIX FIRST) |
| 4 | software-engineer | Characterisation tests for every non-chat HTTP route | `tests/characterisation/` passes twice on HEAD on the disposable stack; route-list test fails if a route has no test (`/ask`, chat excepted); golden responses stored | Tests only | 3 | work-auditor | PENDING |
| 5 | chat-orchestrator | Chat characterisation tests with a fake ModelProvider | Pass twice on HEAD; tests recording `/ask` / `chat_facts` marked to flip in step 6; no real model call | Tests only | 4 | work-auditor | PENDING |
| 6 | chat-orchestrator | **Fix R3-5:** remove `/ask` and `chat_facts` | `/ask` 404; `chat_facts.py` gone; no chat request writes alerts/incidents (test); out-of-scope reply wording **owner-approved**; static UI callers handled; other characterisation unchanged | Only these paths | 5 | work-auditor + security-reviewer + spec-guardian | PENDING |
| 7 | software-engineer | **Config box (pilot 1):** one Settings object; all PG*/OLLAMA*/ANZMA* env reads in one place | Box DoD; grep shows env reads only in Config; defaults identical (test); **auth-off hardening (owner 2026-12-09):** `.env` cannot set `ANZMA_AUTH_DISABLED`, loud warning when auth is off, security validation at import (tests) | Move/wrap only | 6 | work-auditor + security-reviewer | PENDING |
| 8 | software-engineer | **DB box slice 1 (pilot 2):** one ConnectionProvider/UnitOfWork replaces the 5 connection paths; both drivers behind it | DoD for connections; no `connect(` outside DB box; commit points unchanged | No SQL moves yet | 7 | work-auditor | PENDING |
| — | owner | **Pilot review point** — review steps 7–8, re-estimate | Owner says go / changes plan / stops | — | 8 | owner | PENDING |
| 9 | software-engineer | **App shell + Container**; `/health` aggregates box `health()` | DoD (shell); no router takes raw callables; characterisation unchanged | Wiring only | 8 + go | work-auditor | PENDING |
| 10 | ai-engineer | **Model box:** A-Model Protocol, `MODEL_PROVIDER` factory, typed outcomes, prompts in versioned files | DoD; prompts byte-identical; `Refused` type exists but not emitted; fake-provider contract tests pass | No rewording; no schema change | 9 | work-auditor + security-reviewer | PENDING |
| 11 | software-engineer | **Identity box (move/wrap only)** incl. auth middleware + scope SQL out of `main.py`, and gateway scope enforcement (R3-11) | DoD; route-policy and RBAC/H1–H6 tests unchanged; coordination note for Ahmed drafted (not sent) | No redesign, no M5 | 0, 9 | work-auditor + security-reviewer | PENDING |
| 12 | software-engineer | **Fix R3-3 removals** incl. migration `023` dropping 016 `app_users` tables | Negative tests: tool enforcement equal or stricter; fresh install migrates cleanly; drop migration **owner-approved** and confirmed with Ahmed | Data change needs OK | 11 | work-auditor + security-reviewer | PENDING |
| 13 | software-engineer | **Ingestion box + Source Registry** | DoD; ingest 1.0 wire contract unchanged; only existing registry data exposed | No new registry features | 12 | work-auditor + security-reviewer | PENDING |
| 14 | software-engineer | **Analytics box** incl. evidence/result cache (R3-11) | DoD; A01/A02 golden tests pass; envelopes byte-identical (excluding `result_id`) | No P3/P4/P6, no KPI builder | 13 | work-auditor + analytics-verifier | PENDING |
| 15 | software-engineer | **Alerts & Incidents box** (engines, loop, Socket.IO push, stream) | DoD; stream replay and scope tests unchanged | No C5 (Ahmed) | 14 | work-auditor + security-reviewer | PENDING |
| 16 | chat-orchestrator | **Chat box** over A-Model / A-Analytics / A-Identity only; tool routing (R3-11) | DoD; answers equal baseline; no SQL in chat | No new refusal behaviour | 15 | work-auditor + security-reviewer + analytics-verifier | PENDING |
| 17 | software-engineer | **Dashboards & Reports box** (reports = empty slot) | DoD; scope-isolation and dashboard tests unchanged; Ahmed coordination flagged; **M1 fixed** (owner, 2026-12-08): Ahmed's `NOT EXISTS` system/building isolation restored in open-incidents and incident-bars queries, his removed test restored and passing | No new features beyond M1 | 16 | work-auditor + security-reviewer | PENDING |
| 18 | connector-engineer | **Connector runner process** in `connectors/` | Own process on disposable stack; imports nothing from `app/`; credential handling unchanged or stricter | Read-only to vendors; no EBO | 17 | work-auditor + security-reviewer | PENDING |
| 19 | software-engineer | **Core side of connector split**; `/setup` test-connection via registry/runner | No Core→connectors allowlist entries; flow matches **owner-approved** step 2 design | — | 18 | work-auditor + security-reviewer | PENDING |
| 20 | software-engineer | **DB box completion:** all remaining SQL/driver imports moved (small audited slices) | SQL/driver allowlist empty or only owner-approved script entries; migrations owned by DB box | No driver consolidation | 19 | work-auditor | PENDING |
| 21 | software-engineer | **Housekeeping**, items approved one by one (`legacy/`, `_agent_answer`, duplicate `014`, `explanation_source`) | Each approved item done with a test, or listed as not approved | Schema changes need OK | 20 | work-auditor | PENDING |
| 22 | software-engineer | **App shell final:** `main.py` wiring only | No SQL, route logic or globals in `main.py`; static UI unchanged | — | 21 | work-auditor | PENDING |
| 23 | qa-gatekeeper | Independent QA on `-p anzma-boxes-qa` | PASS/FAIL/BLOCKED with commit: fresh install, all suites vs baseline, import guard, each `health()`, A01/A02, `/dashboard` + `/setup` regression, connector runner end to end; stack removed | Never self-certifies | 22 | work-auditor | PENDING |
| 24 | plan-keeper | Docs and status update | Docs state only what step 23 verified; open items carried forward | `CLAUDE.md` only with OK | 23 | work-auditor | PENDING |

Read-only parallel allowed: step 0 alongside step 1 (only if the owner says so).

## Not in this work order
Swapping any box; C1 KPI builder, C4 module toggles, C5 incident config; reports, multi-dashboards, snapshots, stable `result_id` (P3); P4/P6; emitting the Refused off-topic behaviour; identity redesign (customer permissions, data category, personnel gate, M5 — Ahmed); EBO; driver consolidation; React console (paused Slice 1 work order).

## Risks
- Ahmed works on auth/dashboards on `origin/main`: agree a freeze or handoff before steps 11, 12, 17 (owner action).
- Integration tests default to `PGPORT=5432` (`tests/integration/test_day2_integration.py:18`); compose defaults DB 5432 / API 8000 / Ollama 11434 (`deploy/compose/docker-compose.yml:24,126,43`). Step 1 must make a live-DB connection impossible.
- Step 19 changes `/setup` "Test connection" (broken today for signed-in users, `connector_setup_api.py:87`, reported).
- Large: ~25 steps, step 20 L-sized. Re-estimate at the pilot review point.
- `docs/plans/HANDOVER_2026-12-08.md` is stale (lists files now committed in `073d282`).

## Log
- 2026-12-08: drafted by work-organizer; Q1–Q6 approved by Amr (R3-11…R3-16); status APPROVED. Step 0 started.
- 2026-12-08 step 0 ACCEPTED by work-auditor (9/9 spot-checked claims confirmed). Findings:
  - Ahmed's identity core (auth_service, account_tokens, passwords, email, migrations 017–020) is byte-identical in HEAD; dashboard builder differs only by H3.
  - **M1 (Low–Medium, security):** HEAD `app/services/database_api.py:319-325` (open incidents) and `:330-340` (incident bars) dropped Ahmed's `NOT EXISTS` system/building isolation (`e5eb86e:app/api/frontend_api.py:164-212`); his test `test_overview_hides_unauthorized_system_tiles_and_scopes_incident_aggregates` was removed. Fix + test planned in step 17 unless the owner moves it earlier.
  - **L1 (functional):** liveness is refused to system-restricted users in HEAD (`rbac.py:292-296`); Ahmed served it filtered. HEAD is stricter.
  - Commit `9f38694` is mislabelled ("Add Claude Code project setup") but holds +5,525/−781 lines of app code.
  - `git stash list` holds `stash@{0}: codex safety save before integrating teammate e5eb86e` (not inspected).
  - Removing authorization.py / managed_* / 016 (step 12) conflicts with nothing on origin/main; `use_case.py` still uses `principal.grants` (123–249) — must be resolved in step 12.
- 2026-12-08 step 1: audit FIX FIRST (exit code said 2, was 4; unguarded 5432 entry points not listed). Both fixed; re-checked by the orchestrator (not work-auditor): all three refusal cases exit 2; unit suite 636 pass / 23 fail / 1 skip at 073d282. ACCEPTED for the unit baseline. Integration baseline NOT trustworthy (27 pass / 44 fail / 23 err / 49 skip on host): most tests need the in-container runner (PGHOST=db) or per-gate databases. A documented integration runner is needed before step 4 (proposed step 1b, ~half a day). `anzma-core-db-1` was auto-started by Docker Desktop, not by an agent.
- 2026-12-08 · Step 2 audited. work-auditor: ACCEPT, ~120 file:line citations checked, all 81 `app/` files mapped; 4 low fixes (Chat→Alerts edge undecided, DB→Analytics constants missing from known violations, `load_settings` vs `Settings.from_env` naming, `def DatabaseUnavailable` typo). spec-guardian: aligned with fixes; unlisted departures (query-gateway bounds/time zone/audit owner, mapping-code owner, §15 'not a departure' footer contradicts §10 row 4, §6 test route/admin-only); no slots named for C1 KPI builder, R3-3 extension, C5; C4 flag location open; 'same behaviour' header omits M1, §9, O2, O7. Waiting for owner decisions.
- 2026-12-08 · Step 2 ACCEPTED by Amr ("apply all"). All 9 doc fixes applied; decisions recorded in `docs/BLACK_BOX_ARCHITECTURE.md` §12a (layout approved; O1 Dashboards; O2 keep fallbacks; O3 decide 023 at step 12; O7 admin health route; O8 routers in app/api; O10 Option B; bounds/time zone -> Analytics, query audit -> Chat; mapping code = Ahmed; slots C1/R3-3 ext/C5 reserved). Still open: C4 flag location, O12 written CEO confirmation, 'identity' naming confirmation. Fixes re-checked by main session, not re-audited.
- 2026-12-08 · Owner decision (Amr): one builder at a time until step 4's characterisation tests exist; after that, independent box steps (no shared files) may run in pairs, each in its own git worktree with its own audit; merging those branches needs owner OK.
- 2026-12-09 · Step 1b audited: FIX FIRST. Numbers in TEST_COMMANDS.md (c) match the log (139 pytest pass / 1 fail / 4 skip / 2 err; scripts 108 pass / 2 fail); host guard still refuses (exit 2, re-run by auditor). Blocking: runner always exits 0; '25 files' should be 20; teardown 'ps/volume empty' and 'generated per run' over-claimed; baseline = 073d282 + uncommitted tooling. Also: guard exception satisfiable inside any container with the fixed marker (low-medium); no unit test for the exception; default log in repo root not ignored. 3 auth/RBAC failures (unauthenticated 200 on /api/v1/freshness; frontend_api auth + RBAC checks) not investigated -> security-reviewer proposed.
- 2026-12-09 · Owner decision (Amr): auto-continue. On auditor ACCEPT go straight to the next step; stop and wait for Amr only on large steps (pilot review after step 8; steps 11, 12, 17 involving Ahmed; steps 18-19 connector split; step 23 QA; any FIX FIRST/REJECT that needs a decision; any security, data, scope or behaviour change; any commit). Before step 3: fix the step 1b problems (runner exit code, the 1 failed + 4 skipped tests, the 33-minute runtime, the 2 frontend_api failures, multi-building not runnable).
- 2026-12-09 · Owner accepted the step 1b fix plan: software-engineer fixes runner + doc (and the owner's extra items: G1 skips, multi-building, runtime); security-reviewer diagnoses the 3 auth/RBAC failures read-only in parallel; after the fixes are audited, commit the step 0-2 docs and test tooling on `boxes/structure` (OK given by Amr for that commit only) and record its hash as the baseline.
- 2026-12-09 · 3 auth/RBAC integration failures: cause = developer `.env` (`ANZMA_AUTH_DISABLED=true`) read by `load_dotenv()` (`app/main.py:30`) inside the test container; not a product bug (security-reviewer, read-only; key lines confirmed). Test runner fix sent to software-engineer. Owner decision (Amr): fix the related Medium weakness in **step 7 (Config box)** — `.env` may no longer disable auth, loud warning whenever auth is off, run `validate_security_configuration()` at import, not only at startup. This is a planned security behaviour change of step 7.
