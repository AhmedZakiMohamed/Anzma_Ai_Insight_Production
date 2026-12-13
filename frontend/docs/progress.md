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
- Real: `audit` (GET /admin/audit) and `roles` (GET/POST/PATCH/DELETE /admin/roles, GET /admin/scope-options). Users went real in Stage 3b (below). Dashboard builder went real in Stage 3c (below). Mocks are kept.
- Switch (`src/mocks/mode.ts`, `MIGRATED` list): a migrated module serves a mock only when
  1. the URL has `?mock=<state>` (error, slow, empty, forbidden, many, readonly, escalate, emailfail). It is remembered for the browser session; `?mock=` (empty) clears it. Applies to both modules.
  2. `VITE_MOCK_MODULES=audit,roles` (dev only, `.env.development.local`) forces those modules to mocks.
- "Mock data" badge: shown only where a mock is serving that screen (Audit/Roles follow their module; other screens follow `VITE_USE_MOCKS`).
- Login: with `VITE_USE_MOCKS=true` auth is a mock session, so real Audit/Roles calls would answer 401. To test real, set `VITE_USE_MOCKS=false` in `.env.development.local` (this makes every non-migrated screen real too, with unverified shapes).
- Mixed mode caveat: Users and Roles must be both real or both mock (role ids differ). `?mock=` forces every migrated module at once, so this only bites with `VITE_MOCK_MODULES` listing one of them.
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

## Stage 3b: Users is REAL by default
`users` is in `MIGRATED` (`src/mocks/mode.ts`). Same switch as 3a: `?mock=<state>` or `VITE_MOCK_MODULES=users` serves the mock; the "Mock data" badge shows only then. Hooks keep their signatures; query keys end in `real`/`mock`.

| Module | Screen / action | Endpoint | State |
|---|---|---|---|
| users | list, search, status filter, paging | GET /admin/users | real, reads sample-verified (active users only) |
| users | status chip counts | GET /admin/users?limit=1 x3 | real; a failing count only blanks that chip |
| users | drawer, access read | GET /admin/users/{id}, GET .../access | real |
| users | edit profile | PATCH /admin/users/{id} | real, NOT verified |
| users | save access | PUT .../access (role_ids + personal codes/scopes) | real, NOT verified |
| users | invite | POST /admin/users/invitations (role NAMES) | real, NOT verified |
| users | resend / revoke invite, reset link | POST .../invitation/resend, DELETE .../invitation, POST .../password-reset | real, NOT verified |
| users | disable / enable | POST .../disable, .../enable | real, NOT verified |
| users | delete | DELETE /admin/users/{id} {confirm_email} | real, NOT verified |
| users | scope options, roles in pickers | GET /admin/scope-options, /admin/roles | real (Stage 3a) |

- Every endpoint exists in `contract/openapi.json`, including revoke invitation; no action is disabled for a missing endpoint.
- Secrets: `invite_url` and any reset link/token are dropped by `normalizeInvitation`; resend / reset responses are discarded unread. Nothing is rendered, logged, toasted, put in the URL or cached.
- Email: 503 on invite = user created, email not sent (warning toast + page banner pointing at Resend invite, list refreshed). 503 on resend / reset = "email was not sent" toast. A 503 with code `ADMIN_DATABASE_UNAVAILABLE` is a normal error, not this case. Expect this path in dev if SMTP is not configured.
- Self: every action on your own row, and Save access in your own drawer, is disabled with a tooltip before any request (CANNOT_MODIFY_SELF). "You" comes from /auth/me `user_id`. Profile save on your own row is NOT blocked (unknown whether the server allows it).
- Server flags `can_disable` / `can_delete` enable Disable / Delete; reasons: self, last administrator (role name heuristic), disable first (active), else "server does not allow this".
- Errors: all codes you listed map to `admin.error.*`; unknown codes show the server message; a 403 without a known code shows the permission copy; never raw JSON. 403 on read = ForbiddenState; on write = toast and the draft stays.
- Nulls / unknown values: roles empty, `last_login_at` / `expires_at` / `disabled_at` null, empty display name (falls back to email), unknown status string (shown as plain text; only Delete is offered, gated by `can_delete`).

### MANUAL TEST CHECKLIST: Users (nothing below is verified for writes until reported)
1. List: loads, total and paging right; search by name and email; status chips Pending / Active / Disabled filter the list and show counts (block one count request in DevTools: list still works, that chip has no number).
2. Open a user: drawer shows profile, roles, last login ("Never" when null), expiry (dash when none). "You" marker is on your own row and drawer. Close restores focus to the row.
3. Invite a throwaway user (e.g. `qa1@example.test`, role Viewer or the least privileged). Read the message: "Invitation emailed" if SMTP works, otherwise the warning "User created, email not sent" with the banner. The new user is listed as Pending either way. Check DevTools only locally for the token; it must not appear anywhere in the UI.
4. Edit profile (name, then email, then expiry). Save, reload: values persist. Invalid email shows the server message.
5. Access tab: change role; add a personal permission; scope "no data access" (no rows) vs all data vs one building/system. Save, reload, values persist. Granting something you do not hold shows the PERMISSION_ESCALATION / ROLE_SCOPE_ESCALATION copy.
6. Disable the throwaway (after activating it, or any non-self active user): confirm, status Disabled, Enable restores Active.
7. Try to disable yourself: the action is disabled with a tooltip, no request is sent. Same for delete / reset / edit access on your row and Save access in your drawer. The last active administrator cannot be disabled.
8. Try to delete an ACTIVE user: disabled with "Disable the user first" (if you force it, the server answers USER_MUST_BE_DISABLED_FIRST).
9. Delete the throwaway (Pending or Disabled): typed-email dialog (wrong email keeps the button off), toast, row gone, drawer closes; audit log still has its entries.
10. Pending user: Resend invite (toast or the "email not sent" message), Revoke invite (confirm, then the state the server leaves; note what it is). Active user: Send reset link (same email behavior).
11. Drawer "View audit log" opens `/admin/audit?target_type=user&target_id=ID` with entries.
12. 403: sign in as a restricted user without `users.manage`: list shows ForbiddenState, Invite and row actions disabled. To create one in dev: invite a user with a limited role; the invitation token exists only in the invite response, so read it from DevTools locally, open the set-password link, then sign in. A write refused with 403 shows a toast and keeps the form.
13. Mocks still work: `/admin/users?mock=error`, `?mock=emailfail`, `?mock=empty`; badge appears; `?mock=` returns to real.

## Stage 3c: Dashboard builder is REAL by default
`dashboardBuilder` is in `MIGRATED` (`src/mocks/mode.ts`). `?mock=<state>` (ok, slow, error, empty, limited, forbidden, invalid, unavailable, scoped, unknown; remembered for the session, `?mock=` clears it) or `VITE_MOCK_MODULES=dashboardBuilder` serves the mock. The "Mock data" badge on the Overview shows only then (or when `VITE_USE_MOCKS=true`, because the widgets' own data is then mock). Hooks keep their signatures; query keys end in `real`/`mock`.

| Module | Screen / action | Endpoint | State |
|---|---|---|---|
| dashboardBuilder | widget catalogue (Add panel, settings scopes) | GET /api/v1/dashboard/widgets | real, sample-verified (5 of 10 widgets in the sample) |
| dashboardBuilder | Overview from the layout, source label | GET /api/v1/dashboard/layout | real, sample-verified (only `source: "role_default"` seen; `"user"` unverified) |
| dashboardBuilder | Save | PUT /api/v1/dashboard/layout | real, NOT verified |
| dashboardBuilder | Restore default | POST /api/v1/dashboard/layout/restore-default | real, NOT verified |
| dashboardBuilder | role default (read) | GET /api/v1/dashboard/layout/default | exists, sample-verified, no screen uses it |
| dashboardBuilder | role-default editor | PUT /api/v1/dashboard/layout/default/{role_id} | OUT of scope, no screen |

- All in-scope endpoints exist in `contract/openapi.json`; nothing is disabled for a missing endpoint.
- Save sends the server layout with only `widgets` replaced (`version`, `theme` untouched). Unknown widget ids and unknown config keys (the server accepts any key in `config`) are kept and sent back. Widgets the server omitted for this user are not in the draft, so they are not re-sent (a save by a restricted user drops them from the stored layout; unverified what the server does).
- Source label: `role_default` = Role default; any other present value = Custom (the saved-layout value is unverified, expected `user`).
- Write responses are not parsed (shape unverified); the refetch after invalidation is the truth. Success toasts reuse the existing wording.
- Permissions: Customize stays usable without `dashboard.customize`; Save and Restore are disabled with the permission tooltip BEFORE any request. A 403 still disables both and keeps the draft.
- Errors by status (plain-string detail, already parsed): 403 not permitted, 422 invalid layout (server sentence kept), 503 storage unavailable.
- If GET /layout fails or is forbidden: static overview + notice + Retry. A real empty layout shows the empty state.
- Requests: layout and catalogue `staleTime` 5 min, 4xx never retried (queryClient). Expect one GET /layout and one GET /widgets per view; one more GET /layout after a save/restore.
- Scope rule (`components/dashboard/scopeRule.ts`) checked against the real catalogue sample (all-null scope = every building and system allowed): a choice is allowed iff some scope pair (b, s) has (b null or b == chosen building) and (s null or s == chosen system); an unchosen key matches only null. Choosing one key that breaks the pair resets the other and announces it.
- The building and system lists in the popover come from GET /dashboard/filters (not part of this stage; real only when `VITE_USE_MOCKS=false`).
- `source_liveness` and `analytics` keep "Not available yet".

### MANUAL TEST CHECKLIST: Dashboard builder (nothing below is verified for writes until reported)
Set `VITE_USE_MOCKS=false` so the widgets' own data is real too.
1. Overview renders from the real layout; the header shows the source (Role default for a user who never saved; Custom after a save).
2. Every widget in the layout renders real data in its card (alerts, incidents, equipment health, freshness, data gaps, chat, overview, trends). Break one (block its request in DevTools): only that card shows its error.
3. Customize: move, resize, add, remove, settings, all by keyboard (arrows / Home / End in the toolbar). Overlap and out-of-bounds moves are blocked inside the card with a message.
4. Settings popover per widget: hours, building, system. Only allowed choices are offered. Pick a combination the catalogue does not allow (restricted user): the other key resets and it is announced.
5. Save: toast, mode closes, Overview shows the new layout. Reload: it persisted and the source is Custom. Note the actual `source` value in DevTools.
6. Theme unchanged after a save (light/dark/system as before; compare `theme` in the GET /layout response before and after).
7. Restore default: confirm dialog, toast, Overview back to the role default, source Role default. Restore is disabled when already on the default and not dirty.
8. A server-side 422 (try a layout the server refuses, e.g. a building outside your scope if you can) shows its sentence inline and keeps the draft.
9. Restricted user (no `dashboard.customize`, fewer widgets): Customize opens; Save and Restore are disabled with the tooltip, no request is sent; the layout is shorter, with no broken cards. Note whether saving as that user drops the hidden widgets.
10. GET /layout failure (block the request): static overview with the notice and Retry; Retry works.
11. Mocks: `?mock=forbidden`, `?mock=invalid`, `?mock=unknown`, `?mock=limited` (also `slow`, `error`, `empty`, `unavailable`, `scoped`) behave as before and the badge shows; `?mock=` returns to real.
12. RTL (switch the language to the RTL one): Move left/right flips direction, grid mirrors.
13. Network tab on /: one GET /layout and one GET /widgets, no loops; leaving and returning within 5 minutes does not refetch them.

## Reports (analytics): REAL result view
- Status: result view built on the real envelope (summary strip, quality/completeness indicator, limitations, truncated notice, sortable table driven by `columns`, evidence popover, CSV export, collapsed Technical details). Module `analytics` is migrated: REAL by default, `?mock=<state>` or `VITE_MOCK_MODULES=analytics` serves mocks (`data | empty | truncated | limits | unknown | invalid | error | slow | forbidden`), with the Mock data badge.
- Sample-verified: envelope keys, both tools' column lists, devices.offline_frequency rows and evidence_refs, empty result. NOT sample-verified: doors.after_hours row values (sample had 0 rows), `complete === true` behaviour, other status/quality values, 4xx messages. Nothing was run against the backend in this task.
- Form: `after_local` input only for doors.after_hours (`?after=HH:MM`, default 20:00, sent as HH:MM:SS); end >= start validated; server 4xx shown as readable text, 403 uses ForbiddenState.
- No paging: the sample had 2 rows and the server marks `truncated`; the table scrolls.

### MANUAL TEST CHECKLIST: Reports (real backend unless noted)
1. doors.after_hours, all buildings, a range with door events: table, summary, "Completeness not confirmed", limitations list.
2. doors.after_hours with one building (top bar): scope shows the building name; rows only for it.
3. devices.offline_frequency, all buildings, then with a building: systems shown in the scope line; offline incidents right-aligned.
4. An empty range: calm "No records found ... in the stored data" text plus the limitations; Export enabled (empty CSV has only the header).
5. After-hours field: only visible for doors; default 20:00; change it, run, reload: `?after=` kept; clear it, run: error text; confirm the request body has `after_local` (HH:MM:SS) for doors and none for devices.
6. End date before start: inline error, no request.
7. Evidence: click the count, popover lists source_code / source_event_id; Escape closes it.
8. Sorting: Tab to a header button, Enter/Space cycles ascending, descending, none; the screen reader says sorted ascending/descending.
9. Export: open the CSV in Excel: Arabic/accents show correctly (BOM), one row per result row, evidence joined with `;`, file name `<tool>_<start>_<end>.csv`. Try a value starting with `=` (mock cannot; check by reading the file).
10. Mock states: `?mock=data`, `empty`, `truncated` (notice with rows shown vs total), `limits`, `unknown` (raw fallback, export disabled), `invalid` (readable error, no JSON), `error`, `slow`, `forbidden`; Mock data badge shows; `?mock=` clears.
11. Technical details: collapsed by default; shows result id, trace id, query version and the raw JSON.
12. RTL and dark mode: table alignment, header icons, dates stay left-to-right, tokens only.
