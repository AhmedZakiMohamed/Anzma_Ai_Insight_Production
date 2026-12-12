# Progress

## Completed
- Application shell and authentication
- Alerts screen
- Live alerts and Socket.IO mock support
- Overview screen (mock-first)
- Equipment screen (mock-first)
- Incidents screen (mock-first)
- auth (mock-first)
- Freshness screen (mock-first; Source liveness tab is a shell until its item shape is sampled)
- Chat screen (mock-first; /chat/questions and POST /chat samples are real, no history schema)
- Administration: Users, Roles, Audit log (mock-first; shapes code-derived, see draft-shapes.md "Admin")
- Dashboard builder, step 1 of 3 (mock-first, shapes code-derived, see draft-shapes.md "Dashboard builder"): API layer, mock with real validation, widget registry, Overview rendered from the layout with the static overview as fallback. Customize button is disabled until step 3.
- Dashboard builder, step 2 of 3: compact widgets (see notes below), per-key config support, Pydantic 422 parsing.
- Dashboard builder, step 3 of 3: customize mode (mock-first; not verified against the real backend).

## Dashboard builder notes
- Split of the old Overview: widget `overview` = System health + Key figures + Incidents by asset (all /dashboard/overview); widget `trends` = Top assets + Events, Temperature, Bandwidth, Access denied (all /dashboard/trends). `StaticOverview` keeps the old full page as fallback.
- Grid: 12 columns, 80px row unit, widgets scroll inside their card. Below md they stack in (y, x) order at natural height (no inner scroll on small screens).
- Step 2 done: compact widgets for alerts, incidents, equipment_health, freshness, data_gaps (8 rows, compact density, reuse the page hooks and columns; a row opens the full screen with its drawer, "View all" in the header) and chat (the same ChatPanel). source_liveness and analytics show "Not available yet" (data shapes unknown). Each widget handles loading, empty, error and forbidden itself and sits in an error boundary.
- Config support is per key in the registry (`supportsConfig`); unusable stored settings are ignored. Step 3 done (see below).
- Per-widget config overrides the TopBar filters for that widget only; a marker shows the override.

## Customize mode (step 3)
- `?customize=1` (replace). `CustomizeMode` owns a local draft; Save sends `{...serverLayout, widgets: draft}` (version and theme untouched, unknown widgets and unusable stored config kept). Success exits the mode; Cancel and leaving the page ask first when dirty (`useBlocker` + beforeunload).
- Per-widget toolbar (one tab stop, arrows/Home/End): Move left/right/up/down, Resize narrower/wider/shorter/taller (min from registry, max to grid edge / 20 rows), Settings, Remove. Edit cells show a summary (size, position, settings), not live data. Blocked moves/resizes show an inline message; every change is announced in one aria-live line. Focus returns to the same button; after Remove it goes to the next widget's toolbar, or the Add panel heading.
- Add panel lists catalogue entries the client knows and that are not on the grid; first free slot, registry default size. Settings popover offers only keys in `supportsConfig`, limited to catalogue scopes; "Use dashboard filters" clears this widget's supported keys only.
- Restore default: confirm dialog, same wording in button, dialog and toast. 403 on save/restore disables both with a tooltip, keeps the draft. Server 422 text shows inline (and as a toast).
- chat: hours + building; analytics: building only (neither takes system).
- Settings choices follow the server's pair-scope rule (`components/dashboard/scopeRule.ts`, see draft-shapes.md); `?mock=scoped` exercises it.
- UX pass: moves swap two same-size aligned widgets, else step into free space, else reject inside that card (role=alert); min/preferred sizes live in `features/overview/widgetSizes.ts` (TODO: take from the backend catalog); edit cells show inert previews over a 12-column guide; widget bodies show a bottom fade while content is cut off; table widgets hide later columns by container width; Overview and Trends have no "View all".
- `ui/popover.tsx` added (from the existing radix-ui package, no new dependency).
- Appearance panel (Customize mode): mode (shared theme store, now with System), 8 accent presets + custom hex, 5-step surface brightness, reset. Device-only, localStorage per user, pre-paint applied. Generator in `src/lib/appearance/`, check via `npm run check:appearance`. See design-system.md section 11.

## Next
1. Analytics

## Development Rule
- Every new screen must follow MOCK-FIRST development.
- Use real contract samples and fixtures whenever available.
- Never invent API response shapes.
- Keep unverified draft shapes separate from frontend-contract.md.
- Clearly distinguish completed frontend implementation from backend-verified integration.

## Capturing real API samples (read-only)
`scripts/capture-samples.mjs` logs in and GETs a hard-coded allowlist (auth/me, admin users/access/roles/permissions/scope-options/audit, dashboard widgets/layout, freshness, liveness, data gaps), max 40 requests, 0.2 s apart, stops at the first 401/403. Output: `contract/samples/real/*.json` (git-ignored until reviewed), max 5 items per list, totals in `_meta`, redacted by default (`--no-redact` writes raw data). Credentials are read from the environment only and never printed or written.
```sh
node scripts/capture-samples.mjs --dry-run      # lists what it would call, no network
read -r "EMAIL?Email: "; read -s "PASSWORD?Password: "; echo   # zsh; in bash: read -r -p "Email: " EMAIL; read -s -p "Password: " PASSWORD; echo
EMAIL="$EMAIL" PASSWORD="$PASSWORD" node scripts/capture-samples.mjs      # BASE_URL defaults to http://localhost:8000
unset PASSWORD
```

## Stage 3a: Audit and Roles are REAL by default
- Real: `audit` (GET /admin/audit) and `roles` (GET/POST/PATCH/DELETE /admin/roles, GET /admin/scope-options). Not real yet: users, dashboardBuilder (still follow `VITE_USE_MOCKS`). Mocks are kept.
- Switch (`src/mocks/mode.ts`, `MIGRATED` list): a migrated module serves a mock only when
  1. the URL has `?mock=<state>` (error, slow, empty, forbidden, many, readonly, escalate, emailfail). It is remembered for the browser session; `?mock=` (empty) clears it. Applies to both modules.
  2. `VITE_MOCK_MODULES=audit,roles` (dev only, `.env.development.local`) forces those modules to mocks.
- "Mock data" badge: shown only where a mock is serving that screen (Audit/Roles follow their module; other screens follow `VITE_USE_MOCKS`).
- Login: with `VITE_USE_MOCKS=true` auth is a mock session, so real Audit/Roles calls would answer 401. To test real, set `VITE_USE_MOCKS=false` in `.env.development.local` (this makes every non-migrated screen real too, with unverified shapes).
- Mixed mode caveat: the Users screen (mock) and its invite / access editor read the REAL roles list, so role ids do not match mock users. Test Users only with `VITE_MOCK_MODULES=roles,audit` or after Users goes real.
- Errors: `{detail:{code,message}}` maps to `admin.error.<code>`; unknown code shows the server message; 403 on read = ForbiddenState, on write = toast, draft kept.
- UI for real data: audit target ids that are API endpoint paths are truncated in the table (full text in tooltip) and wrapped in the drawer; no `#` prefix for non user/role targets; unknown actions/target types show the plain code. Nothing is filtered client-side.
- Writes (create / edit / delete role) are NOT verified against the real backend until you report back.

## Audit toggle
"Hide access events" Switch on the Audit filter bar, ON by default. Server-side only: sends `exclude_action=api.access_granted` (`ACCESS_GRANTED_ACTION` in `src/api/normalize.ts`); rows are never filtered client-side, so total and paging stay right.
- URL: absent = hidden; `?access=show` = shown. Changing it resets the offset. It is not counted as a filter and "Clear filters" leaves it alone.
- Conflict: with `action=api.access_granted` the exclusion is not sent; the switch shows off and disabled with a tooltip.
- Honesty: while excluding, a polite status note "Access events are hidden. Show" sits above the table; empty states and the `?audit=ID` "not in these results" drawer mention it and offer "Show access events".
- Mock mode honors `exclude_action` (same semantics; action + exclude gives an empty page). Mock keeps its `api.access_granted` rows.
- The "View audit log" links (target_type + target_id) are unchanged and unaffected.

### MANUAL TEST CHECKLIST: Audit toggle
1. Default view (`/admin/audit`): switch ON, request has `exclude_action=api.access_granted`, note visible, real total about 41 (380 without).
2. Toggle off: URL gets `access=show`, total about 380, note gone, offset reset. Toggle on: param removed.
3. Deep link `/admin/audit?access=show` loads with the switch off; reload and a shared link keep the state; other filters (dates, actor, target) combine with it.
4. `?action=api.access_granted`: no `exclude_action` sent, rows appear, switch is off and disabled, tooltip explains (hover and keyboard focus). Clear the action: switch returns to its URL state.
5. Paging with the toggle on and off: page size, next/prev, total and "N entries" follow the server; past-the-last-page still shows the empty-page state.
6. Empty result with the toggle on (e.g. a filter with only access events) mentions hidden access events and offers "Show access events".
7. `?audit=ID` for an access-event ID with the toggle on: "not in these results" hints at hidden events, "Show access events" opens it. With the toggle off, the old copy shows.
8. "View audit log" from a user drawer and a role drawer (`target_type`/`target_id`) still lists their entries; clicking a target link works.
9. Mock mode (`?mock=many`, `VITE_MOCK_MODULES=audit`): the toggle hides the 3 `api.access_granted` rows; action + exclude (via URL) cannot happen from the UI; `?mock=empty` shows the hidden-aware empty state.
10. RTL and dark: switch, label, note and tooltip lay out correctly (logical spacing), contrast is fine.
11. A11y: switch has the name "Hide access events" and announces its on/off state; the note is read once when it appears, not on every page change.

### MANUAL TEST CHECKLIST (real backend, use a scratch role)
Setup: backend running, `VITE_USE_MOCKS=false`, sign in as an Administrator. Badge "Mock data" must NOT appear on Audit or Roles.
1. Audit list loads; many `api.access_granted` rows are expected (noisy). Total and paging counts look right.
2. Filters: action, target type, target id, actor id, from/to dates; each updates the URL and the list; clear works; inverted dates show the error without a request.
3. Paging: next/prev, page size 25/50/100, past-the-last-page offset shows the empty-page state.
4. Open a row: drawer shows time, action, actor, target (long endpoint path wraps), IP, detail (null shows a dash). Close returns focus to the row.
5. Deep link `?audit=ID` for an entry outside the current page: shows "not in these results".
6. Roles list loads (system roles badged, scopes summarized).
7. Create a throwaway role: toast, row appears, drawer opens; an audit `role.created` entry exists.
8. Edit its permissions, then scopes: "no data access" (no rows) vs "all data"; narrow a building/system. Save, reload, values persist (codes, not ids).
9. Role drawer "View audit log" opens `/admin/audit?target_type=role&target_id=ID` with those filters and shows the entries.
10. Delete the throwaway role: confirm, toast, gone. Deleting a role with users shows the ROLE_IN_USE copy.
11. System role (Administrator/Operator/Viewer): name, description, scope locked; only permissions editable; delete unavailable.
12. Restricted user (no roles.manage / audit.view): Roles and Audit show ForbiddenState; write actions disabled or toast on 403, draft kept.
13. Force mocks still work: `/admin/audit?mock=error`, `?mock=empty`, `?mock=many`, `/admin/roles?mock=forbidden`; badge appears; `?mock=` returns to real.
