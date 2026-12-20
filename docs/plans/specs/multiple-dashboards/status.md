# Multiple Dashboards: status

Status: Phase 1 COMPLETE (accepted by the owner 2026-12-20; committed locally as `9df8c08`). Phase 2 COMPLETE (declared complete by the owner 2026-12-20; implemented, tested and committed locally on `main` as `1e27af4`; see "Phase 2" below). P0 Baseline stays PARTIAL. Phase 3 IMPLEMENTED and verified 2026-12-20 (uncommitted on `main`; see "Phase 3" below). Nothing is pushed: local, GitHub, development database and test databases are separate states.

Source of the plan: `docs/ANZMA_AI_INSIGHT_PLATFORM_EVOLUTION_PROPOSAL.md` sections 3.4 (roadmap) and 3.7 (acceptance criteria). This file records status and evidence only. It is not a spec.

Phase 1 is committed locally on `main` (`9df8c08`), not pushed. Local, GitHub, development database and test databases are separate states; see "Environment state" below.

## Status table

| Item | Status | Scope |
|---|---|---|
| P0 Baseline | PARTIAL | Git/migration review, baseline tests, DB testing process, API contract generation |
| P1-A Database | COMPLETE | `dashboards` table, legacy layout copy, `dashboard_layouts` preserved (migration `028_dashboards.sql`) |
| P1-B Backend | COMPLETE | Dashboard management APIs, backward-compatible legacy `/layout*` APIs |
| P1-C Frontend | COMPLETE | Dashboards workspace, switcher, create / rename / duplicate / delete / set default, per-dashboard Customize Mode, default-dashboard deletion warning |
| Phase 1 | COMPLETE | Multiple Dashboard Foundation |
| Phase 2 | COMPLETE (committed locally, `1e27af4`) | Independent customization: layout v2, widget instance IDs, custom titles, per-dashboard saved filters, repeatable widgets (migration `029_dashboard_layout_v2.sql`) |
| Phase 3 | IMPLEMENTED, verified (uncommitted) | Personal / shared / role-based dashboards: grants to users and roles (view or edit), per-user default, version conflict check, `dashboard.share` (migration `030_dashboard_sharing.sql`) |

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
- Git: branch `main`, Phase 1 committed locally (`9df8c08`), Phase 2 committed locally (`1e27af4`), nothing pushed, two existing stashes untouched. (Earlier text in this file saying Phase 1 was uncommitted described the state before that commit.)

## Phase 2: Independent Widget Customization (2026-12-20, COMPLETE, committed locally as `1e27af4`)

Owner decisions D1-D5 (2026-12-20): frontend-generated instance IDs validated by the backend; precedence widget config > URL filters > saved dashboard filters > system defaults; role defaults stay layout v1; a v1 save that would lose v2 content is refused (409), never silently dropped; custom titles yes; Overview and Assistant (chat) cannot repeat, every other type can.

**What changed.** Layout v2 (`instance_id` per placement, `config.title`, dashboard-level `filters`), read-time upgrade of v1 (instance id = widget type, no stored data rewritten), v2 written on every user save, migration 029 (only widens `ck_dashboards_schema_version` to `IN (1, 2)`), contract/types regenerated for the dashboard schemas only, frontend `LayoutWidget` split into `instanceId` + `type`, Dashboard filters panel, filter bar on `/dashboards/:id`, switcher no longer carries URL filters to another dashboard, mocks and i18n updated.

**Evidence (all on throwaway stacks unless stated).**
1. Unit: 2450 passed, 1 skipped, 0 failed (host Python 3.x, full `tests/unit`). The API image lacks `zeep`, `lxml` and `cryptography`, so 5 EBO/TLS tests fail there; they pass on the host and none touches Phase 2 code.
2. Integration on disposable PostgreSQL 16: 14 existing + 12 new dashboard tests pass (`tests/integration/test_dashboard_widgets_v2_api.py`): repeats with own settings, isolation between dashboards, per-instance permission and scope, v1 read/upgrade, lossy-v1-save 409, role default stays v1, duplicate, DB constraint (1 and 2 only), migration 029 repeatable and rewrites no data.
3. Frontend: `tsc -b --noEmit` 0, `oxlint` 0, `npm run build` OK.
4. Browser acceptance (headless Chrome, two rounds, production build of the working tree): legacy v1 dashboard opens unchanged and its first save upgrades it; Alerts x3 numbered and independent; Overview/Assistant once only; titles, per-card settings, persistence across reload and re-login; saved filters seeded into the address on open, not carried by the switcher, edited and applied in one step on Save; duplicate copies instances, titles and filters and stays independent; view-only user cannot save (also 403 over HTTP for create, legacy PUT and dashboard PUT; another user's dashboard is 404). No 4xx/5xx from `/api/v1/dashboard/*`.
5. Development environment: backed up first (`~/anzma_backups/anzma_20261220_104031.dump`, checksum verified, 53 table-data entries), migration 029 applied with the Compose `migrate` service, API recreated on a new image; `scripts/verify_schema.sql` OVERALL OK; row counts unchanged apart from the new `schema_migrations` row and one `audit_log` row.

**Known limits.** Alerts supports System only (endpoint limit), Incidents/Freshness/Gaps no hours; choosing the default 24 h is not written to the address, so a shared link on a dashboard with a saved period falls back to it; a view-only user can still open `?customize=1` (Save stays disabled); building markers on cards show the raw code; roll-back to pre-029 code cannot read a dashboard saved as v2; no automated frontend tests.

## Phase 3: Personal / Shared / Role-Based Dashboards (2026-12-20, uncommitted on `main`)

Owner decisions D1-D9 (2026-12-20), implemented as approved: view sharing first, then edit and conflicts (D1); separate `dashboard.share` permission seeded to every role that holds `dashboard.customize`, share targets limited to what the owner may see (D2); role defaults in `dashboard_layouts` unchanged, role sharing uses grants (D3); widgets outside the viewer's permissions or scope are hidden with a neutral count (D4); an editor's save is refused with 409 if their view hides content (D5); editors change the layout only, rename/delete/reset/share are owner-only (D6); deleting an owner deletes their dashboards and grants by cascade, the admin is warned and it is audited, disabled users keep theirs (D7); per-user default in `dashboard_user_prefs` (D8); shared dashboards do not count toward the 20 limit (D9).

**Slices.**
- 3A backend: migration 030 (`dashboards.version`, `dashboard_grants`, `dashboard_user_prefs`, permission `dashboard.share`); `app/api/dashboard_sharing.py` (access resolution, listing, grants, share targets, audit); routes `GET/PUT /dashboards/{id}/grants`, `GET /dashboards/share-targets`; shared dashboards in the list and detail (`access`, `owner_name`, `version`, `hidden_widget_count`); copy of a shared dashboard becomes the caller's own; `POST /dashboards/{id}/default` stores the caller's own preference for shared ones.
- 3B edit and concurrency: `PUT /dashboards/{id}/layout` with `If-Match: <version>` (428 for an editor without it, 409 `DASHBOARD_CONFLICT` when stale, 409 `DASHBOARD_HIDDEN_CONTENT` for D5); the owner may still save without it (older clients).
- 3C frontend: Shared with me section, share dialog, read-only mode and "Save as my copy", editor mode, conflict banner (reload, or keep my changes as my own copy), hidden-widget notice, shared-aware delete warning, switcher groups, admin user-delete warning; contract and types regenerated for the dashboard and admin-user schemas only.
- 3D: this section.

**Audit actions written:** `dashboard.shared`, `dashboard.access_changed`, `dashboard.unshared`, `dashboard.deleted`, `dashboard.edited_by_editor`, `dashboard.hidden_content_dropped_by_owner`, `dashboard.deleted_with_owner`.

**Evidence (disposable stacks only, then the development database).**
1. Backend unit: 2458 passed, 1 skipped, 0 failed (host Python, full `tests/unit`, after the final code change).
2. Integration on disposable PostgreSQL 16 (API image with the working tree mounted): 60 pass = 14 Phase 1 + 12 Phase 2 + 34 Phase 3 (`tests/integration/test_dashboard_sharing_api.py`: user and role grants, membership changes, best-of grants, data-scope hiding, filters, copy, limit, per-user default and its fallbacks, grants audit, validation, share-target rules, delete, D5, conflicts incl. a real concurrent race, editor limits, legacy routes, D7 delete counts and audit, DB constraints, migration 030 repeatable and data-preserving, permission seeding).
3. Frontend: `tsc -b --noEmit` 0, `oxlint` 0, `npm run build` OK, `check:appearance` OK.
4. Browser acceptance (headless Chrome, one context per user, production build, isolated database; owner side run as an Administrator because of defect 1 below): view recipient, data-scope hiding notice, edit + conflict banner and copy, per-user defaults, revocation, role sharing, delete warning, 20-limit with shared items, admin delete warning, no unexpected 4xx/5xx from `/api/v1/dashboard/*`. No cross-user data leak was found.
5. Independent read-only security review: no critical or high findings. Fixed from it: the old `POST /layout/restore-default` route no longer deletes a shared dashboard (M1), a non-ASCII digit in `If-Match` is a 400 not a 500 (L1), a recipient's default change no longer locks the owner's row (L5), an owner save that drops content an editor added is audited (M2, audit only).
6. Development database: backed up first (`~/anzma_backups/anzma_20261220_131839.dump`, checksum verified, 53 table-data entries, no existing backup removed), migration 030 applied with the Compose `migrate` service, API recreated on a new image (healthy), `scripts/verify_schema.sql` OVERALL OK (its table/column/index lists were extended for the new objects). Row counts unchanged except `role_permissions` +6 (the new permission on the 6 roles holding `dashboard.customize`), `schema_migrations` +1, and the audit rows those changes wrote.

**Owner decisions of 2026-12-21 (implemented).**
- D2 revised: any user with `dashboard.share` finds any ACTIVE user (not themselves) and any ordinary (non-personal) role by a search of at least 2 characters; nothing is listed without a query; users return display name and work email only, roles name only; max 20 per kind; 30 searches per user per minute (429); control characters are a 422. A new or changed grant is re-checked by id (active user / ordinary role). Data stays filtered by the recipient's own permissions and scope.
- D5 revised: a layout save by ANYONE (owner or editor, new and legacy routes) that would drop content their own permissions or scope hide is refused with 409 `DASHBOARD_HIDDEN_CONTENT`, nothing changes, and each refusal is audited as `dashboard.save_rejected_hidden_content`. Explicit reset / restore-default remain allowed.
- From the security re-review: once a dashboard has any grant, even the owner must send `If-Match` (428 otherwise), and the old single-layout save refuses (409) a shared default, so a blind save can never overwrite an editor's work. The home page opens a shared default by id.

**Final evidence (2026-12-21).** Unit 2458 passed / 1 skipped; integration 65 passed (Phase 1+2+3); `tsc`, `oxlint`, build, appearance check clean; two full browser rounds plus a targeted round on headless Chrome per user (A-M incl. all 11 scenarios, the three earlier fixes, the new rules); second independent security review: no critical/high; dev database re-verified with `verify_schema.sql` all OK and the dev API rebuilt on the final code. Browser-verified earlier but not re-run after the very last two UI tweaks: share-search error text, own-copy button disabled at the 20 limit while customizing (build, types and lint are green).

**Known limits (not blocking).**
- A 2-character search can match most people when everyone shares an email domain. The system Administrator ROLE is not a share target (individual administrator users are). It is rate limited and returns only name and email, per the approved D2; tighten (prefix match, 3 characters) only if you want it.
- Reset of a shared dashboard (owner only, explicit) is not audited and can remove editor-added content; the confirmation dialog now warns of this and names how many people or roles share it. Added on owner approval: a reset of a dashboard that has recipients (new route and old restore-default) writes a `dashboard.reset` audit row with widget counts before and after and the recipient count.
- A dashboard whose widget references a deleted building or removed widget type counts that content as hidden and cannot be saved by anyone (copy or reset are the ways out; nothing is lost).
- Grants stay in force if the owner later loses `dashboard.share`; data stays filtered per viewer. Copying a shared dashboard and choosing a shared default are not audited. An open page keeps showing a revoked dashboard until reload. Every refused save writes one audit row (no throttle).
- Seen, not caused by sharing: tiles a user may open but cannot use show "no access" and are not counted as hidden; the first-dashboard "blank" option starts from the role layout; direct `/admin/users` shows JSON on the test nginx (the real deployment's routing was not checked); the walkthrough database lacked incident tables so overview/alerts answered 500 there.
- No automated frontend tests exist. The migration has not run on production data.

**Final checks (2026-12-21).** Administrator ROLE excluded from share targets (new integration test covers role search, grant by id refused with 422, administrator users still shareable); share-search error text, the own-copy button disabled with visible reason at the 20 limit (customize notice and conflict banner), and the shared-reset warning were verified in headless Chrome. Unit 2458 passed / 1 skipped; integration 66 passed.
