# Hand-over note: state at 2026-12-15 (read this first in a new chat)

Owner: Amr Eldesouky (Platform/UI). Teammate Ahmed (AhmedZakiMohamed) owns auth/RBAC and works after the black boxes are finished. Repo: E:\Anzma Working\Anzma Platform Production. Remote: https://github.com/AhmedZakiMohamed/Anzma_Ai_Insight_Production.git

## 1. Git state (verified 2026-12-15)
- Local branch `boxes/structure`, local `main` and `origin/main` all point to 21f29aa. GitHub has only the `main` branch (the owner deleted the side branches).
- 21f29aa is a merge of Ahmed's e5eb86e into our black-box restructuring. The tree equals the tree tested by isolated runner 24d (294 characterisation passed, exit 0). An audit found no functional hunk of e5eb86e missing.
- UNCOMMITTED in the working tree (nothing committed or pushed since 21f29aa; commit only after the owner says so, with explicit paths, never `git add -A` at the repo root):
  1. G-71 (analytics registry and coverage file loaded when the Container is built): app/boxes/analytics/api.py, app/boxes/analytics/impl/tools/production_coverage.py, app/shell/container.py, tests/unit/test_shell_container.py. Isolated runner 24e: exit 0, failed=0, 294 passed. Docs fixed 2026-12-15 (uncommitted): docs/BLACK_BOX_ARCHITECTURE.md, KNOWN_ISSUES.md, docs/CHANGE_COORDINATION.md; the work-order Log has the G-71 entry and the register lines for G-45, G-46, G-50, G-70, G-71, G-76, G-84 are marked CLOSED.
  2. The docs above and docs/plans/work-orders/2026-12-08-black-box-structure.md (Log entry and register lines), plus docs/product_reference/Anzma_AI_Insight_v0_2_Engineering_Architecture.md: two route names changed to match the code (POST /chat; GET /api/v1/alerts/stream?after_id=). Owner decision: the doc changes, not the code.
  3. New file docs/plans/work-orders/2026-12-15-ebo-connector-integration.md (EBO plan, PARKED).
  4. This hand-over note.
- The untracked `%SystemDrive%/` folder at the repo root is junk; only the owner deletes it.

## 2. What is done
- Black-box restructuring (steps 0-24) is on GitHub main: nine boxes under app/boxes (config, db, model, ingestion, analytics, alerts, chat, dashboards, identity), each with api.py, errors.py and a private impl/; app/shell wires them; app/main.py is 12 lines; the connector runner is a separate process; the import guard (tests/unit/test_box_boundaries.py plus the shrink-only allowlist, 5 entries) passes.
- Gaps phase partly done: G-5, G-7, G-9, M1, G-14, G-15a, G-16, G-26, G-45, G-46, G-50, G-70, G-76, G-80 (ingestion half), G-84, G-160 and others closed (see the register at the end of docs/plans/work-orders/2026-12-08-black-box-structure.md and its Log).

## 3. Open finding to decide first
- On a clean copy of origin/main (no .env), tests/unit/test_rbac_liveness_scope.py::DatabaseErrorTextTests::test_503_does_not_echo_driver_text_on_dashboard_and_incident_routes fails (500 instead of 503). Verified cause: PGPASSWORD is not set, so MissingSecret is raised (app/boxes/db/impl/provider.py:52) and the route only catches database errors. With ANZMA_ENVIRONMENT=local the file passes 7 of 7. The owner's .env sets both. The audit agent also saw 1099 passed / 1 failed / 15 skipped on a clean copy (reported, not re-run by me).
- DECIDED by the owner 2026-12-15 and DONE (uncommitted): the test now sets ANZMA_ENVIRONMENT=local in `DatabaseErrorTextTests.setUp` (tests/unit/test_rbac_liveness_scope.py); verified 7 of 7 on a clean copy of origin/main without .env. Product unchanged; mapping MissingSecret to 503 in the routes remains an optional later change (G-186).
- The merge commit message of 21f29aa says "unit and contract suites at baseline"; that was not checked on a clean copy.

## 4. Latest audit (2026-12-14, work-auditor, read-only, reported)
- Structure matches the plan. Product is about half of v0.2: built = ingest, connector SDK and reference REST connector, door and device analytics, live alerts (not tested live); partial = maintenance tool, chat refusals, widget, dashboards; missing = reports, React console, customer KPI builder, module switches, per-query chat audit, attendance lateness, reusable result_id; connector_management_api.py is not mounted.
- Document conflicts the owner resolved: EBO is IN Phase 1 (memory note updated); route names: the doc changes. Open: the register contradicts its own Log (G-45, G-46, G-50, G-70, G-76, G-84 are listed open there but closed in the Log).

## 5. EBO integration (PARKED, owner decided "save it until we think of anything new")
- Plan: docs/plans/work-orders/2026-12-15-ebo-connector-integration.md. Design: Driver (read-only), Mapper, Emitter, Supervisor; EBO via web services (EWS) and MQTT first; Smart Connector is optional, not a must.
- Facts read in code: connectors/sdk/contracts.py already defines capability protocols (including event subscription); only reference_rest exists; connectors/runner/service.py is a connection-check server; ingest accepts telemetry, event and state records. Runner Docker image never built (G-177).
- Next for the owner: meeting with the EBO engineer. Likely cause of "Smart Connector has no endpoint" (reported, untested): the SBO REST Provider cannot read IO-bus or field-controller points while the SOAP/EWS REST Provider can. Seven questions and a one-day test are in the chat brief (EBO version/licences, where fire and energy points live, which provider and error, EWS enabled/hosted/read-only account, network path, read rate, read-only guarantee). Phase 0 items are in the work order.

## 6. Remaining gaps work ("finish them all"; order: status-unclear, runnable checks, behaviour gaps)
- G-27 (anchor "last N hours" on the latest stored record; re-records chat golden fallback_alert_count_hours.json); G-130/G-124 (runner DNS limit via compose dns_opt); ingest hardening for G-76 M1 + G-75 + G-77 (body-size check before parsing, concurrent-lookup cap, negative cache; pre-auth IP limiter is an ops decision) plus L2; G-67 (needs a rule decision); G-179, G-183, G-185, G-181, G-182, G-176, G-173-175, G-177, G-178; verification not run: task5_parity_compare DB mode, manage_users reset-password, migration 023 on a populated database, real SMTP / live Socket.IO, G-8.
- Parked for Ahmed: G-73, G-61, G-10, G-133; the Ahmed note docs/plans/work-orders/2026-12-11-ahmed-identity-note.md is an unsent DRAFT (also add: freshness routes return 200/403 for an invalid system_type where e5eb86e returned 400; all-access dashboard numbers differ from his code by owner decision 22b).
- Owner decisions still open: 14 simulator tests skipped on Windows (keep skips vs POSIX-only check); G-94/G-105 golden for unknown-building message; G-168; G-48 (route exposing Container.health()); tool_runner building check and G-156; Arabic review (G-21/G-32); fixture review V-01; deleting the `%SystemDrive%/` folder.

## 7. Hard rules (from the owner; keep)
- Never commit, push, merge, rebase, reset, force-push or open a PR without the owner's explicit OK; never commit secrets or .env; never stash or switch branches.
- Never connect to any existing database (localhost:5432 is the live stack); tests/unit/conftest.py and tests/contract/conftest.py block real connects. Docker only through scripts/test/run_integration.sh with an explicit anzma-boxes-* project name, host ports 18000-19999 only; never touch anzma-core, anzma-insight or teammates' stacks. Runner: `ANZMA_TEST_PROJECT=anzma-boxes-X bash scripts/test/run_integration.sh .test-logs/run-X.log` (about 10-12 minutes; run in the background; success = TESTS CONTAINER EXIT CODE 0, DONE failed=0, 294 passed).
- Goldens are never re-recorded without the owner's decision. Never edit PowerPoint files.
- The Edit/Write tool hook was mis-targeted at an old worktree (.claude/worktrees/handover-analysis-fbba9f): edit with Bash + python, preserve each file's line endings (many files are CRLF; .sh files stay LF), work in the main checkout by absolute path.
- Commit messages end with the Co-Authored-By line given in the session. Style: plain short English, answer first, label verified / reported / assumed / recommended, one step at a time.
