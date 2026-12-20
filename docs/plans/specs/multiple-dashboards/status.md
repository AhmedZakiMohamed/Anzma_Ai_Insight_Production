# Multiple Dashboards: status

Status: Phase 1 ACCEPTED as COMPLETE by the owner on 2026-12-20. Phase 2 IMPLEMENTED and verified on 2026-12-20 (uncommitted on `main`; see "Phase 2" below). P0 Baseline stays PARTIAL. Phase 3 NOT STARTED.

Source of the plan: `docs/ANZMA_AI_INSIGHT_PLATFORM_EVOLUTION_PROPOSAL.md` sections 3.4 (roadmap) and 3.7 (acceptance criteria). This file records status and evidence only. It is not a spec.

All Phase 1 work is **uncommitted on `main`** (nothing committed or pushed). Local, GitHub, development database and test databases are separate states; see "Environment state" below.

## Status table

| Item | Status | Scope |
|---|---|---|
| P0 Baseline | PARTIAL | Git/migration review, baseline tests, DB testing process, API contract generation |
| P1-A Database | COMPLETE | `dashboards` table, legacy layout copy, `dashboard_layouts` preserved (migration `028_dashboards.sql`) |
| P1-B Backend | COMPLETE | Dashboard management APIs, backward-compatible legacy `/layout*` APIs |
| P1-C Frontend | COMPLETE | Dashboards workspace, switcher, create / rename / duplicate / delete / set default, per-dashboard Customize Mode, default-dashboard deletion warning |
| Phase 1 | COMPLETE | Multiple Dashboard Foundation |
| Phase 2 | IMPLEMENTED, verified (uncommitted) | Independent customization: layout v2, widget instance IDs, custom titles, per-dashboard saved filters, repeatable widgets (migration `029_dashboard_layout_v2.sql`) |
| Phase 3 | NOT STARTED | Personal / shared / role-based dashboards |

## P0 Baseline: unresolved items (retained)

- **Failing baseline test.** The characterisation test for `GET /dashboard` (the static HTML page) fails on a body-hash mismatch. The golden file was last changed in an earlier commit and no uncommitted edit touches `app/dashboard`, so it looks pre-existing, but that is unproven. The earlier note attributing it to CRLF line endings was never tested. Not fixed.
- **DB testing process is not a repeatable procedure in the repo.** The throwaway-PostgreSQL validation was done with temporary scripts. The integration tests do refuse to run against a non-disposable database (`tests/integration/pg_guard.py`, and the dashboard tests require `PGHOST=db` and the database `anzma_dashboard_builder_test` inside a container).
- **API contract generation not re-verified.** `frontend/contract/openapi.json` contains the dashboards routes and `src/api/types.ts` is modified, but the contract was not regenerated and compared with the types.

## Acceptance evidence (Phase 1)

All results were observed on throwaway stacks (new PostgreSQL 16 container, API from the working tree, Vite dev server), never on the development database. 2026-12-20.

1. **Browser walkthrough, 10 of 10 checks passed.** Create A and B; customize A and save; B unchanged (API JSON byte-identical); switch; refresh each; log out and in; both dashboards and independent layouts persisted; default behavior (first dashboard becomes default, set as default, restore default); no dashboard-related console or network errors.
2. **Duplicate action, browser checks passed.** Menu order Open, Rename, Duplicate, Set as default, Delete; "Copy of X" prefill; name conflicts prefill "(2)", "(3)" and a typed duplicate name gives an inline 409; description copied; copy has an identical layout and is independent; original byte-identical; new dashboard opens; persistence after refresh and re-login; 20-dashboard cap disables New and Duplicate and a 21st create is refused (409); a view-only user gets 403 on create/copy. The Duplicate menu item for a view-only user was verified through the API only, because that user owns no dashboards and so has no row menu.
3. **Default-dashboard deletion warning, browser checks A to F passed.**
   - Non-default dashboard: original dialog, unchanged.
   - Default dashboard with others remaining: distinct warning that names the successor (most recently updated remaining dashboard, matching the server rule); Cancel and Escape change nothing; confirming promotes that dashboard (badge and API), and `/` opens it.
   - Only dashboard: separate warning; after deletion the empty state shows and `/` returns to the role default.
   - Dialog is a modal `alertdialog` with title and body exposed, focus lands on Cancel, Tab stays inside.
   - No unexpected console or network errors.
4. **Backend: 14 of 14 integration tests pass** (`tests/integration/test_dashboard_builder_api.py`, including `test_copy_is_independent_and_role_default_start_uses_the_role_default`), run from the `anzma-insight-api` image against a disposable database. Last run after the deletion warning change.
5. **Frontend static checks:** `tsc -b --noEmit` exits 0 and `oxlint` on `src/features/dashboards`, `src/components/dashboard` and `src/lib/i18n.ts` exits 0 (last run after the deletion warning change). The full `npm run build` was not run.

## Known limits and open product questions (not blocking acceptance)

- No automated frontend tests exist (no test script in `frontend/package.json`); frontend behavior is evidenced by the browser checks above.
- The legacy `/api/v1/dashboard/layout*` routes now read and write the default row in `dashboards`. The old `dashboard_layouts` table is no longer updated once the feature is used, so it goes stale. Rolling back to pre-028 code would lose edits made after migration.
- The migration's legacy copy was verified by the integration test on a disposable database. It has not run on real layout data: the development database had no legacy layouts.
- The dashboards list is not sorted by name, and the "Updated" column does not show which dashboard would take over after the default is deleted (the warning text does).
- The empty state for a user without `dashboard.customize` still invites them to create a dashboard.
- Duplicate opens the plain dashboard view, while New opens Customize Mode.
- The deletion warning works out the successor in the browser from the list; the server makes the final choice. They matched in testing.
- The development console showed `net::ERR_ABORTED` on `/chat/questions` during navigation and, for a view-only user, a 403 on `/api/v1/alerts/stream/latest`. Neither is dashboard-related.

## Environment state (2026-12-20)

- Development database (`anzma-insight-db-1`): backed up first to `~/anzma_backups/anzma_20261220_084020.dump` (checksum verified). Migrations `025` to `028` applied with the Compose `migrate` service; `scripts/verify_schema.sql` returned OK on every check; row counts and the Administrator role and permissions were unchanged.
- Development API (`anzma-insight-api-1`) recreated on the image built from the working tree at that time (`261d43c7`). It does **not** include the later Duplicate and deletion-warning changes, which are frontend-only and are served by Vite.
- Git: branch `main`, all Phase 1 files uncommitted, two existing stashes untouched.

## Phase 2: Independent Widget Customization (2026-12-20, uncommitted on `main`)

Owner decisions D1-D5 (2026-12-20): frontend-generated instance IDs validated by the backend; precedence widget config > URL filters > saved dashboard filters > system defaults; role defaults stay layout v1; a v1 save that would lose v2 content is refused (409), never silently dropped; custom titles yes; Overview and Assistant (chat) cannot repeat, every other type can.

**What changed.** Layout v2 (`instance_id` per placement, `config.title`, dashboard-level `filters`), read-time upgrade of v1 (instance id = widget type, no stored data rewritten), v2 written on every user save, migration 029 (only widens `ck_dashboards_schema_version` to `IN (1, 2)`), contract/types regenerated for the dashboard schemas only, frontend `LayoutWidget` split into `instanceId` + `type`, Dashboard filters panel, filter bar on `/dashboards/:id`, switcher no longer carries URL filters to another dashboard, mocks and i18n updated.

**Evidence (all on throwaway stacks unless stated).**
1. Unit: 2450 passed, 1 skipped, 0 failed (host Python 3.x, full `tests/unit`). The API image lacks `zeep`, `lxml` and `cryptography`, so 5 EBO/TLS tests fail there; they pass on the host and none touches Phase 2 code.
2. Integration on disposable PostgreSQL 16: 14 existing + 12 new dashboard tests pass (`tests/integration/test_dashboard_widgets_v2_api.py`): repeats with own settings, isolation between dashboards, per-instance permission and scope, v1 read/upgrade, lossy-v1-save 409, role default stays v1, duplicate, DB constraint (1 and 2 only), migration 029 repeatable and rewrites no data.
3. Frontend: `tsc -b --noEmit` 0, `oxlint` 0, `npm run build` OK.
4. Browser acceptance (headless Chrome, two rounds, production build of the working tree): legacy v1 dashboard opens unchanged and its first save upgrades it; Alerts x3 numbered and independent; Overview/Assistant once only; titles, per-card settings, persistence across reload and re-login; saved filters seeded into the address on open, not carried by the switcher, edited and applied in one step on Save; duplicate copies instances, titles and filters and stays independent; view-only user cannot save (also 403 over HTTP for create, legacy PUT and dashboard PUT; another user's dashboard is 404). No 4xx/5xx from `/api/v1/dashboard/*`.
5. Development environment: backed up first (`~/anzma_backups/anzma_20261220_104031.dump`, checksum verified, 53 table-data entries), migration 029 applied with the Compose `migrate` service, API recreated on a new image; `scripts/verify_schema.sql` OVERALL OK; row counts unchanged apart from the new `schema_migrations` row and one `audit_log` row.

**Known limits.** Alerts supports System only (endpoint limit), Incidents/Freshness/Gaps no hours; choosing the default 24 h is not written to the address, so a shared link on a dashboard with a saved period falls back to it; a view-only user can still open `?customize=1` (Save stays disabled); building markers on cards show the raw code; roll-back to pre-029 code cannot read a dashboard saved as v2; no automated frontend tests.
