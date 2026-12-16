# Progress

## Completed
- Application shell and authentication
- Alerts screen
- Live alerts and Socket.IO mock support
- Overview screen (mock-first)
- Equipment screen (real by default since Stage 3d, see "Stage 3d: Equipment is REAL by default")
- Incidents screen (mock-first)
- auth (real by default since Stage 3d; mock only under ?mock=)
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

## Stage 2: Phase 2 contract drift review (done)
- Reviewed all `p2_*` samples plus the analytics and liveness samples against `contract/openapi.json`, the Raw models, normalizers, hooks and consuming components. Findings table: `docs/contract-refresh.md` "Stage 2: Phase 2 sample drift review".
- Fixed: chat `count`/`session_state` absent (was "Count: NaN"), nullable equipment `last_seen`/`reason`, nullable trends arrays, filters `assets`, KPI `unit`, alert `title`, alert `evidence.source`, incidents `alert_ids` nulls, analytics `quality`, liveness typed from the schema (items and nullable envelope). Mock support unchanged.
- Remaining unverified: liveness items (no real item captured; `state` values unknown), incident and alert evidence event items, `recommended_actions` items, alert `explanation`, `/dashboard/summary` (no sample, unused), overview `to` vs `as_of`, filtered-system tiles, equipment null `floor`.
- Remaining frontend gap: the Liveness tab draws no rows (shows "not available yet" even when `total > 0`).
- Not fixed on purpose: `Date`/string-literal typing of the quicktype models (type-only; tracked by `@ts-expect-error` in contractChecks.ts).

## Next
1. Analytics

## Development Rule
- Every new screen must follow MOCK-FIRST development.
- Use real contract samples and fixtures whenever available.
- Never invent API response shapes.
- Keep unverified draft shapes separate from frontend-contract.md.
- Clearly distinguish completed frontend implementation from backend-verified integration.

## Capturing real API samples (read-only)
`scripts/capture-samples.mjs` logs in and calls a hard-coded allowlist. Phase 1 (`--phase1`, GET only): (auth/me, admin users/access/roles/permissions/scope-options/audit, dashboard widgets/layout, freshness, liveness, data gaps). Phase 2 (default, files `p2_*.json`, phase 1 files are kept; `--all` runs both): see below. Max 60 requests, 0.2 s apart, stops at the first 401/403. Output: `contract/samples/real/*.json` (git-ignored until reviewed), max 5 items per list, totals in `_meta`, redacted by default (`--no-redact` writes raw data). Credentials are read from the environment only and never printed or written.
```sh
node scripts/capture-samples.mjs --dry-run      # lists what it would call, no network
read -r "EMAIL?Email: "; read -s "PASSWORD?Password: "; echo   # zsh; in bash: read -r -p "Email: " EMAIL; read -s -p "Password: " PASSWORD; echo
EMAIL="$EMAIL" PASSWORD="$PASSWORD" node scripts/capture-samples.mjs      # phase 2; BASE_URL defaults to http://localhost:8000
unset PASSWORD
```

### Phase 2 capture (Incidents, Alerts, Overview, Chat, Reports)
- GET: `/incidents` (the OpenAPI declares no `limit` here; only the 5-item truncation applies), `/incidents/{first id}`, `/incidents/{id}/evidence`, `/alerts?limit=5`, `/alerts/{first id}`, `/dashboard/{filters,summary,overview,trends,equipment-health}` (first system and building from `/dashboard/filters`, window 6 h; summary uses `building_id` plus `start_time`/`end_time`), `/chat/questions`.
- Exactly two read-only POSTs: `POST /chat` (`{message: <first suggested question>}`) and `POST /api/v1/analytics/execute` (first enum value of every enum in `AnalyticsRequest`, dates inside the last 7 days, `building_code` from the filters; the schema has no system field). A 4xx on a POST records status and error code only, no retry.
- Guard refuses: POST `/incidents/{id}/status`, `/alerts`, `/alerts/run`, `/alerts/{id}/explain`, `/events`, `/api/v1/ingest/*`, any PUT/PATCH/DELETE, any `/admin` path not in phase 1, any query or body field not in `contract/openapi.json`, a third POST. `--dry-run` self-tests this and prints the requests.
- Redaction adds: free-text keys (message, description, note, comment, reason, title, summary, explanation, location, text, ...) and people/address keys (cardholder, employee, visitor, owner, operator, `*_by`, phone, address) become `text N`; keys, types, nulls, enums and numbers stay. Chat and analytics outputs keep their text (only emails, IPs, tokens and people keys are replaced) with strings cut to 200 chars.
- Output: `contract/samples/real/p2_*.json`. The summary lists method, endpoint, status, top-level keys, array lengths and non-2xx.

## Stage 3a: Audit and Roles are REAL by default
- Real: `audit` (GET /admin/audit) and `roles` (GET/POST/PATCH/DELETE /admin/roles, GET /admin/scope-options). Users went real in Stage 3b (below). Dashboard builder went real in Stage 3c (below). Mocks are kept.
- Switch (`src/mocks/mode.ts`, `MIGRATED` list): a migrated module serves a mock only when
  1. the URL has `?mock=<state>` (error, slow, empty, forbidden, many, readonly, escalate, emailfail). It is remembered for the browser session; `?mock=` (empty) clears it. Applies to both modules.
  2. `VITE_MOCK_MODULES=audit,roles` (dev only, `.env.development.local`) forces those modules to mocks.
- "Mock data" badge: shown only where a mock is serving that screen (every screen follows its own module switch).
- Login: auth is real by default; a mock session exists only under `?mock=` (see "State of the frontend").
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
Setup: backend running, sign in as an Administrator. Badge "Mock data" must NOT appear on Audit or Roles.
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
`dashboardBuilder` is in `MIGRATED` (`src/mocks/mode.ts`). `?mock=<state>` (ok, slow, error, empty, limited, forbidden, invalid, unavailable, scoped, unknown; remembered for the session, `?mock=` clears it) or `VITE_MOCK_MODULES=dashboardBuilder` serves the mock. The "Mock data" badge on the Overview shows only then. Hooks keep their signatures; query keys end in `real`/`mock`.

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
- The building and system lists in the popover come from GET /dashboard/filters (not part of this stage; real unless the overview or equipment module is mocked).
- `source_liveness` and `analytics` keep "Not available yet".

### MANUAL TEST CHECKLIST: Dashboard builder (nothing below is verified for writes until reported)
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

## Stage 3d: Reports (analytics) is REAL by default
`analytics` is in `MIGRATED` in `src/mocks/mode.ts` (it was already there; this stage added nothing to the code). Real by default; `?mock=<state>` (session-sticky, `?mock=` clears) or `VITE_MOCK_MODULES=analytics` serves the mock; the "Mock data" badge (PageHeader `mockModule="analytics"`) shows only then.

| Module | Screen / action | Endpoint | State |
|---|---|---|---|
| analytics | Reports run (doors.after_hours, devices.offline_frequency) | POST /api/v1/analytics/execute | real read via POST; envelope, columns, offline rows, evidence_refs and empty result sample-verified; doors.after_hours rows NOT verified (sample had 0 rows) |
| analytics | CSV export | client side, no endpoint | local, NOT verified in Excel until reported |

Not touched in this addition: models, normalizers and mocks (no new sample captured). Nothing was run against the backend.

## Reports (analytics): result view details
- Status: result view built on the real envelope (summary strip, quality/completeness indicator, limitations, truncated notice, sortable table driven by `columns`, evidence popover, CSV export, collapsed Technical details). Module `analytics` is migrated: REAL by default, `?mock=<state>` or `VITE_MOCK_MODULES=analytics` serves mocks (`data | empty | truncated | limits | unknown | invalid | error | slow | forbidden`), with the Mock data badge.
- Sample-verified: envelope keys, both tools' column lists, devices.offline_frequency rows and evidence_refs, empty result. NOT sample-verified: doors.after_hours row values (sample had 0 rows), `complete === true` behaviour, other status/quality values, 4xx messages. Nothing was run against the backend in this task.
- Form: `after_local` input only for doors.after_hours (`?after=HH:MM`, default 20:00, sent as HH:MM:SS); end >= start validated; server 4xx shown as readable text, 403 uses ForbiddenState.
- No paging: the sample had 2 rows and the server marks `truncated`; the table scrolls.

### MANUAL TEST CHECKLIST: Reports (real backend unless noted; nothing is tagged verified until reported back)
0. Default view has no "Mock data" badge; `?mock=data` shows it and it survives navigation; `?mock=` removes it. Network tab: one POST per Run click, no request on page load, none on a 401 loop; a 4xx is not retried automatically.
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

## Stage 3d: Equipment is REAL by default
`equipment` is in `MIGRATED` (`src/mocks/mode.ts`). `?mock=<state>` (error, slow, empty, forbidden, many, nulls; remembered for the session, `?mock=` clears it) or `VITE_MOCK_MODULES=equipment` serves the mock; the "Mock data" badge on the page header shows only then.

| Module | Screen / action | Endpoint | State |
|---|---|---|---|
| equipment | table, row drawer (row fields only, no detail endpoint) | GET /dashboard/equipment-health (`hours`, `system_type`, `building` = building code) | real, sample-verified (one capture: 6 h, HVAC, one building, 2 rows) |
| equipment | system and building dropdowns | GET /dashboard/filters | real, sample-verified; follows the `equipment` module switch (shared with the other screens' top bar) |
| equipment | equipment_health widget (Overview) | same endpoint, same hook | shares the page's query when the filters are equal |

- Drift fixed: the normalizer now tolerates null counts (N/A, never 0), null `floor`, null/missing `name`/`zone`/`building`, missing `window`/`items`, unreadable dates, unknown or null `status` (neutral "Unknown" pill, or the server's own text when it sent one) and unknown system codes (shown as sent). The filters normalizer tolerates null `systems`/`buildings`/`assets`. The mock now reads the session variant (it used to read only the URL, so it lost its state on navigation) and has a `nulls` switch.
- Query key: `['equipment','health',{hours,systemType,building},'real'|'mock']`, built in the hook from the three server filters only. `staleTime` 30 s, 4xx not retried (queryClient), 401 never retried.
- Paging, search, status chips and sorting are client side (the endpoint has none); they live in the URL (`status`, `q`, `sort`, `dir`, `limit`, `offset`, `asset`, `density`); hours/system/building too (`hours`, `system`, `building`).
- Read-only: no write actions.
- Not verified: system types other than HVAC (the sample has only HVAC; the query sends UI codes such as `NETWORK`/`ACCESS`), status values other than OK/WARNING, null `floor`/`last_seen`/counts (OpenAPI declares only `reason` and `last_seen` nullable), the `building` filter by anything but code.

### MANUAL TEST CHECKLIST: Equipment (real backend unless noted)
1. Open `/equipment`: table loads, no "Mock data" badge, header shows window, count and as-of. Network tab: ONE `GET /dashboard/equipment-health?hours=24` and one `GET /dashboard/filters`.
2. Period: change it (e.g. 6 h). URL gets `hours=6`, one new request with `hours=6`, data changes. Back to 24 h removes the param.
3. System: pick each system. URL `system=...`, request `system_type=...`. Note any system (especially Network, Access control) where the server returns an error or no rows although the dropdown lists assets, and the code the request sent.
4. Building: pick one. URL `building=<code>`, request `building=<code>`; rows only for that building. Combine all three; "Clear" in the top bar resets them.
5. Reload with those URL params: same view, the dropdowns show the same selection.
6. Empty: a filter combination without assets (or `?mock=empty`): "No assets in this window" with a clear action. Search for nonsense: "No assets match these filters" with Clear.
7. Client side: status chips (counts match rows), search (name, zone, reason), sorting by each header (keyboard: Tab to the header, Enter; `aria-sort`), page size 25/50/100 and next/previous (`?mock=many` has 120 rows). Any change resets to page 1; a stale `offset` shows the last page.
8. Row drawer: click or Enter on a row opens it (`?asset=ID`), Escape closes and focus returns to the row; reload with `?asset=` keeps it open; an id not in the results shows "Asset not in this window".
9. Null metrics (`?mock=nulls`): counts show N/A (never 0), floor omitted from the location, "Never" for last seen, a `NO_DATA` status shows a neutral pill with that text, no crash, sorting still works.
10. Errors: `?mock=error` (error state with Retry), `?mock=slow` (skeleton ~3 s), `?mock=forbidden` (ForbiddenState). Real: block the request in DevTools: error state, Retry refetches once. A server 403 shows the forbidden state. Expired session: back to login, no request loop.
11. Overview widget (equipment_health): with the same filters as the page, one equipment-health request serves both when both are mounted; a widget with its own override sends its own request.
12. Dark mode and RTL: pills, rail, columns and drawer mirror; numbers and dates stay readable; no raw JSON anywhere.
13. `?mock=` clears the mock: the badge disappears and real data returns.
14. No loops: leave the page open for a minute; no repeated requests (no refetch on focus).

## Stage 3d: Alerts is REAL by default
`alerts` is in `MIGRATED` (`src/mocks/mode.ts`). `?mock=<state>` (error, slow, empty, forbidden, many, nulls; remembered for the session, `?mock=` clears it) or `VITE_MOCK_MODULES=alerts` serves the mock (list, detail and the mock live socket together); the "Mock data" badge in the page header shows only then.

| Module | Screen part | Endpoint | State |
|---|---|---|---|
| alerts | list, filters (severity, status, system), paging | GET /alerts (`severity`, `status`, `system_type`, `limit`, `offset`) | real, sample-verified (p2_alerts: RESOLVED; p2_alerts_open: `status=OPEN` returned 5 of 7, all OPEN, WARNING/CRITICAL, THRESHOLD, HVAC/CCTV; `status=ACKNOWLEDGED` returned 0 rows, so ACKNOWLEDGED rows and its detail are unverified) |
| alerts | detail drawer, deep link `?alert=ID` | GET /alerts/{id} | real, sample-verified for the envelope; p2_alert_open adds an OPEN detail: `evidence` has `facts` (a text note and a float), `source`, empty `events`, empty `thresholds`, `event_count` 0; `explanation` and `explanation_source` null. Event items, threshold values and a non-null explanation are still unverified |
| alerts | live indicator | Socket.IO `new_alert`, GET /api/v1/alerts/stream[/latest] | behavior unchanged; follows the module switch for the mock socket |
| alerts | Overview alerts widget | same hook and key | shares the page's query when filters are equal |

- Query keys: list `['alerts','list',filters,'real'|'mock']` (filters stay at index 2, `alertCache` reads it), detail `['alerts','detail',id,'real'|'mock']`. `staleTime` 30 s, 4xx not retried, 401 never retried.
- Vocabularies: unknown severity, status or detection method show a neutral "Unknown" badge (they used to fall back to Info / Open / Threshold, which misreported them); an unknown system code is shown as sent; missing text shows N/A. Timestamps go through `RelativeTime` (formatRelative / formatDateTime); a null or unreadable one shows N/A instead of throwing.
- Evidence is normalized in `normalizeAlertDetail`: null block, null facts/thresholds/events/event_count and malformed events all degrade to the "no evidence" / "no events" text.
- Explain and Run detection: added in Stage 3e (below). The "Enabled in a later step" tooltip was never shipped in code (no such string in `src`), so none had to be removed.
- Socket review: dedupe by id (`seen` set, capped 2000), backfill from the last seen id on every connect, exponential retry (1 s to 30 s) that a new connect or disconnect cancels; a 403 or refused socket stops for good. No loop found.

### MANUAL TEST CHECKLIST: Alerts (real backend unless noted)
1. Open `/alerts`: table loads, no "Mock data" badge. Network tab: ONE `GET /alerts?limit=50&offset=0`.
2. Filters: severity, status, system each send the UPPERCASE value (`severity=CRITICAL`, `status=OPEN`) or the UI system code; the URL holds the filters; a filter change resets to the first page; "Clear" removes them. A filter with no rows shows the filtered empty state.
3. Paging: change page size (25/50/100) and move next/previous; the offset is in the URL, the count line matches the total, no duplicate request per click. Open `?offset=99999`: "This page has no alerts" with a "First page" button.
4. Click a row: drawer opens with `?alert=ID`, one `GET /alerts/{id}`; Esc closes it and focus returns to the row.
5. Deep link: paste `/alerts?alert=ID` for an alert that is NOT on the current page: the drawer loads it by id. An unknown id shows the error state with Retry (no raw JSON).
6. Detail content: severity, status, detection, times (hover shows the full date), evidence "no evidence / no events" text when empty. Explanation shows "No explanation is stored" when null.
7. Severity filter: choose Critical and confirm only critical rows; reload keeps it.
8. Live: leave the page open a minute; the header shows Live state. Trigger a new alert on the backend: it appears on the first page without a reload (highlight 3 s), not twice; on page 2 the "new alerts" bar appears instead. Stop the backend and restart it: the state goes Reconnecting then Live, no duplicate rows, no request storm (watch the Network tab: stream backfill requests, one per reconnect).
9. Mocks: `?mock=empty` (empty state), `?mock=error` (error + Retry), `?mock=forbidden` (forbidden state, no retry), `?mock=slow` (skeleton ~3 s), `?mock=many` (paging), `?mock=nulls` (N/A values, neutral Unknown badges, drawer with null/empty evidence). Badge shows in each; `?mock=` clears it.
10. Keyboard: Tab to a row, Enter opens the drawer, Esc closes; filters and paging reachable by Tab; the count announcement is polite.
11. RTL and dark mode: switch both; columns, drawer, badges stay legible, timestamps stay LTR, no hardcoded colors.
12. No request loops: idle for 2 minutes with the page open; only the socket traffic and no repeated `GET /alerts`.
13. Overview: the alerts widget with the same system filter shares the page's request when both are mounted.
Nothing here is tagged verified until reported back.

## Stage 3d: Overview is REAL by default
`overview` is in `MIGRATED` (`src/mocks/mode.ts`). Real is the default; any `?mock=<state>` forces the mocks for the session (`?mock=` clears it); `VITE_MOCK_MODULES=overview` forces this module's mock in dev. Overview mock variants are prefixed so they do not collide with the layout mock: `?mock=overview-error | overview-slow | overview-empty | overview-forbidden | overview-nulls | overview-single`. Any other `?mock=<state>` (e.g. `?mock=error`) fails only the dashboard layout (`dashboardBuilder`), so the static fallback is shown over normal Overview data. The "Mock data" badge shows only when the Overview figures or the layout really come from a mock. Mocks live in `src/mocks/overview.ts` (moved out of `src/mocks/index.ts`; the fixtures are unchanged).

| Module | Screen / widget | Endpoint | State |
|---|---|---|---|
| overview | system health strip, KPI grid, incidents by asset (widget `overview`, page header "as of", static fallback) | GET /dashboard/overview (`hours`, `system_type`, `building`) | real, sample-verified (one capture: 6 h, HVAC, one building; `kpis` truncated to 5 of 9 in the sample) |
| overview | top assets, events, temperature, bandwidth, access-denied charts (widget `trends`, static fallback) | GET /dashboard/trends | real, sample-verified (same capture; arrays truncated to 5 of 24 buckets) |
| overview | system / building dropdowns | GET /dashboard/filters | real, shared by all screens; follows the `overview` or `equipment` switch |
| overview | (none) | GET /dashboard/summary | NOT used by any screen, no sample: left alone |

- Query keys: `['dashboard','overview'|'trends',{hours,systemType,building},'real'|'mock']`, built in the hook from the three server filters only. The header, the `overview` widget and the static fallback all call `useOverview`, so equal filters make one request; same for `useTrends`. `staleTime` 30 s (queryClient default), 4xx not retried, 401 never retried.
- Drift fixed: normalizers no longer throw on a missing `window`/`systems`/`kpis`/`incident_bars`/`buckets`/`top_assets`, null counts (0), null/NaN series values (gaps), series longer or shorter than `buckets` (cut or padded), unknown keys in `events_by_system` (ignored), unreadable dates, unknown system codes (tile left out; incident row shown without its system hint). `Kpi.value` is `number | null` in the model. `access_denied: null` (no access-control system in scope) is now kept as null and shows "Access control is not in your scope" instead of the "No denied access" message. Top-assets rows no longer use the label as key (duplicates).
- KPIs: `avg_zone_temp` (HVAC only) and `avg_packet_loss` (Networking only) show "N/A" plus a short explanation when null, never 0; other null KPIs get the generic text. This is code behavior from the stated backend semantics: the sample's `kpis` was truncated to 5 of 9, so a real null KPI has not been seen.
- Charts: a reading with gaps on both sides (or a single bucket) is drawn as a dot (a line needs two points); empty series show the empty state.
- Errors: 403 on read shows the forbidden state, other failures the error state with Retry, in the page, the widgets and the fallback. Read-only: no write actions here (Customize belongs to the dashboard builder module).
- Not verified: system types other than HVAC in `systems`/`incident_bars` (the sample was filtered to HVAC yet listed all five tiles), a real null KPI, `window.as_of` vs `window.to` (the header uses `to`, then `as_of`), `access_granted` (ignored, null in the sample), `access_denied: null`, the building filter by anything but code, a non-24-bucket `bucket_minutes`.

### MANUAL TEST CHECKLIST: Overview (real backend unless noted; nothing is tagged verified until reported back)
1. Open `/`: the header, system strip, key figures, incidents by asset and the charts render from the backend, no "Mock data" badge. Network tab: one `GET /dashboard/overview`, one `GET /dashboard/trends`, one `GET /dashboard/filters`, one `GET /api/v1/dashboard/layout`.
2. Change the system, then the building, then the period: each change makes exactly one overview and one trends request; the previous data stays visible (dimmed state is fine) while loading; reload keeps the filters (URL).
3. Pick a system or building with no data: empty panels with a "Clear filters" action, no 0 shown for N/A KPIs.
4. KPIs: with a non-HVAC system, "Average zone temperature" shows N/A with "Only reported for HVAC..."; with a non-Networking system, packet loss shows N/A with the Networking text; hover the info icon for the definition. Never a 0 for those.
5. Charts: single reading shows a dot; a series with gaps breaks the line; temperature or bandwidth with no readings shows the empty state; access denied shows "not in your scope" when the server sends null and "No denied access" when all zero.
6. Mocks: `?mock=overview-slow` (skeletons ~3 s), `overview-error` (error + Retry in each widget, one retry per click), `overview-forbidden` (forbidden state, no retry), `overview-empty`, `overview-nulls` (N/A KPIs, gaps, unknown system tile left out), `overview-single`. Badge shows in each; `?mock=` clears it.
7. Static fallback: `?mock=error` (layout fails, Overview figures stay normal): the notice with Retry and the fixed Overview appear; with the real backend, block `GET /api/v1/dashboard/layout` instead. The fallback and the widgets share one overview request per filter set.
8. 401: sign out in another tab and reload: login redirect, no request loop.
9. Keyboard: Tab reaches the KPI info buttons (tooltip opens on focus) and Retry buttons; charts have text summaries and a hidden data table for screen readers.
10. RTL and dark mode: both on; strip, KPI cards and charts stay legible (charts stay LTR), no hardcoded colors.
11. No request loops: idle 2 minutes, no repeated `GET /dashboard/*`.

## Stage 3d: Freshness is REAL by default
`freshness` is in `MIGRATED` (`src/mocks/mode.ts`). Real is the default; any `?mock=<state>` forces the mocks for the session (`?mock=` clears it); `VITE_MOCK_MODULES=freshness` forces this module's mock in dev. Variants: `?mock=error | slow | empty | forbidden | many | stale | nulls | items` (`items` = two synthetic Liveness rows, Liveness only). The "Mock data" badge shows only when the Freshness screen (and the freshness / data-gaps overview widgets, which share the hooks) really comes from a mock.

| Module | Screen | Endpoint | State |
|---|---|---|---|
| freshness | Freshness tab (+ overview widget) | GET /api/v1/freshness (`system_type`, `building`, `state`, `asset_code`, `limit`, `offset`) | real, sample-verified (5 of 27 rows, all MISSING, `snapshot_stale: true`) |
| freshness | Data gaps tab (+ overview widget) | GET /api/v1/data-gaps (`status`, `system_type`, `building`, `asset_code`, `limit`, `offset`) | real, sample-verified (5 of 27 rows; `status` only ever `open`, `cause` only `UNKNOWN`) |
| freshness | Source liveness tab | GET /api/v1/sources/liveness (`building`, `limit`, `offset`; no `system_type`) | real, envelope verified only (`total: 0`); item shape UNVERIFIED, tab says "Format not verified" |

- Query keys: `['freshness','list'|'gaps'|'liveness', filters, 'real'|'mock']`; the page and the overview widgets share them. `staleTime` 30 s, 4xx not retried, 401 never retried.
- Stale snapshot: when `snapshot_stale` is true a banner shows `evaluation_age_seconds` ("last evaluation ran X ago"; without an age the banner says only that the snapshot is out of date). The "as of" stamp is `evaluated_at`. Not hidden by any filter.
- Paging: `limit` (25/50/100) and `offset` in the URL; the Next button follows the service's `next_offset` (null = last page).
- State chips: `state_counts` (UPPERCASE keys -> lowercase; unknown keys count as Unknown). Data gaps: status select lists only `open` (the only value in the sample); causes are shown as received (underscores as spaces) with "Unknown" for a missing value.
- Drift fixed: normalizers tolerate missing/null `items`, `state_counts`, timestamps, ages, intervals, `cause`, `cause_history`, and unknown `freshness`/`record_kind`/cause values; unreadable dates show N/A (no 1970 or RangeError); a null age shows N/A, not 0.
- Liveness: no field is assumed. Rows stay as received (`LivenessRow`); columns are the keys present (first appearance order), headers are the raw keys, objects go through `SafeValue`. Keys that look like credentials or links (token, secret, password, key, cookie, url, link...) are not drawn at any depth. `total` 0 shows "No sources have reported yet". Paging by `limit`/`offset`. Building filter only (system filter stays disabled with its tooltip).
- Not verified: Liveness items (any), `FRESH`/`STALE`/`UNKNOWN` rows, other gap statuses/causes, a null `last_observed_at`, whether `state_counts` follow the `state` filter, whether `building` is accepted as a code. No write actions on this screen.

### MANUAL TEST CHECKLIST: Freshness (real backend unless noted; nothing is tagged verified until reported back)
1. Open `/freshness` with no filters: the Freshness tab loads real rows, no "Mock data" badge; one `GET /api/v1/freshness`. Repeat for `?tab=gaps` (`/api/v1/data-gaps`) and `?tab=liveness` (`/api/v1/sources/liveness`).
2. Building filter: set a building on each tab; each tab makes one new request and the URL keeps `building`. System filter: works on Freshness and Data gaps, disabled with a tooltip on Liveness.
3. Stale snapshot: with a stale backend snapshot (`snapshot_stale: true`) the banner shows the age on Freshness and Liveness; "as of" shows the evaluation time. `?mock=stale` shows it with the mock.
4. Chips: the counts match `state_counts`; clicking a chip filters (URL `state=`), clicking again clears; counts do not collapse to 0 when a chip is active (unverified against the real service: report what you see).
5. Paging: page size 25 then Next/Previous; the range text and the Next button follow `next_offset`; reload keeps `limit`/`offset`; `?offset=9999` shows the "past the last page" state with a "Back to first page" action.
6. Search by asset code and clear it; open a row (drawer), close it (focus returns to the row), Back button closes the drawer; "View gap" jumps to the Data gaps tab with the gap open.
7. Data gaps: the status select shows only "Open"; the cause column shows "Unknown" for UNKNOWN; open a gap drawer.
8. Liveness: with `total` 0 the calm "No sources have reported yet" state shows with the "Format not verified" note; if the service returns rows, check the columns are the keys received and nothing looks like a token or link. `?mock=items` shows the generic table with synthetic rows (object cell opens as JSON, null shows a dash).
9. Empty states: truly empty (`?mock=empty`), filtered (search with no match: "Clear filters"), and a building with no rows (clear action).
10. `?mock=slow` (skeleton ~3 s), `?mock=error` (error + Retry, one request per click), `?mock=forbidden` (forbidden state, no retry), `?mock=nulls` (N/A ages and times, "DEGRADED" shown as Unknown, `SENSOR FAULT` cause), `?mock=many` (paging). Badge shows for each; `?mock=` clears it.
11. 401: sign out in another tab and reload: login redirect, no loop. Tabs keep `tab` and filters in the URL (Back/forward, reload).
12. RTL and dark mode: banner, chips, tables (the Liveness table scrolls sideways), drawers; no hardcoded colors. Keyboard: tabs by arrow keys, rows by their asset button, pagination buttons.
13. No request loops: idle 2 minutes on each tab, no repeated requests; the Overview freshness and data-gaps widgets share the page's request for equal filters.

## Stage 3d: Incidents is REAL by default
`incidents` is in `MIGRATED` (`src/mocks/mode.ts`). Real is the default; any `?mock=<state>` forces the mock for the session (`?mock=` clears it); `VITE_MOCK_MODULES=incidents` forces it in dev. The "Mock data" badge (page header) shows only when the mock serves the screen. The overview incidents widget shares the page's query key.

| Module | Screen | Endpoint | State |
|---|---|---|---|
| incidents | list (page, overview widget) | GET /incidents (`system_type`, `building`) | real, sample-verified (5 of 19 rows, statuses open and resolved only, one grouping rule) |
| incidents | detail drawer, deep link `?incident=ID` | GET /incidents/{id} | real, sample-verified (`recommended_actions` was empty, item shape from OpenAPI only; the drawer does not render it) |
| incidents | evidence section | GET /incidents/{id}/evidence | real, sample-verified for the envelope and `facts`; all three sampled alerts had `events: []`, so event rows are NOT verified |
| incidents | Acknowledge / Resolve | POST /incidents/{id}/status body `{status}` | real, NOT verified (write; response never sampled, not read) |

- Drift fixed: `Incident` raw model typed as plain strings (the old quicktype enums rejected `acknowledged` and any new value); `alert_ids` items nullable (OpenAPI: `[null]` on the list route); normalizers no longer throw on null text, null/unreadable dates (shown N/A), null alert ids, unknown status (shown open), unknown severity (info), unknown grouping rule ("Other"). Evidence now goes through a normalizer (`normalizeIncidentEvidence`, reuses the alert evidence cleaner): missing `alerts`/`events`/`facts`/`unverified` are empty, never a crash. `contractChecks.ts`: incident checks now pass without the old suppressions (two remain for the null `alert_ids`).
- Not in the data / not verified: `acknowledged` status in a real response, event rows and `recommended_actions` items, the status POST error codes (OpenAPI lists only 422; the code treats 409, 404 and 422 as "stale": refetch plus message), the real `incidents.ack` / `incidents.resolve` gating by the server, whether `building` accepts a code (the item carries the building NAME), what `system_type` does (incidents carry no system).
- Status change: Acknowledge needs `incidents.ack`, Resolve needs `incidents.resolve` (`usePermissions`): disabled with the tooltip "Your role does not include the permission for this action." BEFORE any request. Resolve keeps its confirm dialog (focus on Cancel, says it is final). Never optimistic: the stepper changes only after the refetch. Success: toast, invalidates `incidents`, `alerts` and `dashboard/overview`. 409/404/422: toast "changed or no longer available", incidents refetched, dialog closed. 403: server message toasted, both actions disabled. Other errors: toast with the server message.
- Mock variants (`?mock=`): `error`, `slow`, `empty`, `forbidden` (reads 403), `many`, `nulls` (null text/date/alert ids, unknown vocabulary), `conflict` (every change 409), `readonly` (every change 403). Status changes persist per browser session.

### MANUAL TEST CHECKLIST: Incidents (real backend unless noted; take a database backup first; writes are NOT verified until reported back)
1. Open `/incidents`: no "Mock data" badge; Network tab: one `GET /incidents`, no repeats on focus within 30 s. Rows keep the server order; severity, status, location, alerts count, dates render; no raw JSON.
2. Filters: status chips (counts), search (title/zone), the global system and building dropdowns (watch the request query: does the server accept the building code and system_type, and what comes back?), clear buttons, empty-filtered state.
3. Open a row: the drawer shows the stepper, fields, timeline and the alert list; URL has `?incident=ID`; reload and Back keep it; Esc closes and focus returns to the row. Open `?incident=999999`: a clear error state, no loop.
4. Evidence section: summary line, per-alert facts; events (record what real event rows look like and report it: that shape is unverified). 403 on evidence: forbidden state only in that section.
5. Alerts in the drawer link to `/alerts?alert=ID`.
6. Acknowledge ONE incident: button, toast, stepper moves to Acknowledged, status pill in the list, overview "incidents by asset" and the alert's status refresh. Note the real response status and any error code.
7. Audit log (`/admin/audit`): the matching event for that acknowledgement exists.
8. Resolve only if you accept a final state: the dialog says it is final, focus starts on Cancel, Esc cancels, Tab stays inside; confirm, then both actions are disabled with the "Resolved is final" tooltip.
9. Stale state: acknowledge the same incident in a second tab, then in the first tab press Acknowledge: expect the message "changed or no longer available" and a refreshed incident (report the HTTP code).
10. Restricted user without `incidents.ack` / `incidents.resolve`: both buttons disabled with the permission tooltip, and NO POST is sent. Without `incidents.view`: forbidden state on the list.
11. `?mock=error|slow|empty|forbidden|many|nulls|conflict|readonly`: each state renders (skeleton, error with retry, empty, forbidden, long list, N/A and "Other" for nulls/unknown values, stale message, 403 toast); the badge shows.
12. Keyboard through list, drawer, stepper and dialog; screen reader announces the result; RTL and dark mode.

## Stage 3d: Chat is REAL by default
- `chat` is in `MIGRATED` (`src/mocks/mode.ts`): real unless `?mock=<variant>` or `VITE_MOCK_MODULES=chat`. Query key ends in real/mock. Page and the overview widget share `ChatPanel`.
- API: `GET /chat/questions` (needs `chat.use`, not requested without it) and `POST /chat` (body `message`, `building_code`, `hours`, `session_state`; `history` and `use_llm` not sent). Permission verified in code: `app/boxes/identity/impl/rbac.py` lines 152-153 map both routes to `chat.use`; the code is seeded in migration 017 and listed in `/auth/me` `effective.permissions` (`*` = all). Not verified against a live `/auth/me`.
- `session_state`: opaque, stored as the last reply returned it (object, null or absent) and sent back unchanged with the next message. Not merged, edited or persisted. A reply without it (analytics replies) therefore clears it; "New conversation" clears it. Failed or cancelled requests leave it untouched.
- Cancel: `AbortController` passed through `request()` (an abort is no longer turned into NETWORK_ERROR). No client timeout; a "still working" hint after 8 s. Leaving the page aborts. A cancelled question returns to the composer. Sends are locked synchronously (ref) and mutations never retry; Resend is a user click only.
- Errors: `src/api/chatErrors.ts` maps 0/400/403/422/429/503/5xx to localized text; server text is never shown. `AUTH_SCOPE_REQUIRED` gets its own message.
- Answers: plain text only (`pre-wrap`, `dir=auto`, wraps long words), sources show a one-line summary with the full text collapsed; null/missing fields are tolerated. New fields shown: `limitations`, `data_as_of` (or "no reliable data time"), `tool_routing` (Ollama/model fallback), analytics result status/completeness/rows.
- Mock variants: `error`, `slow` (answer 20 s), `forbidden`, `empty`, `unavailable`, `rules`, `long`, `arabic`, `fallback`, `nulls`. Default mock reply carries a `mock_turns` counter that only grows if session_state was sent back unchanged.
- Arabic: answers render RTL by `dir=auto`; the UI catalogue is still English only (no `ar` catalogue exists yet).

### Chat vs Dashboard/Reports parity (code and sample evidence only; NOT verified on live data)
1. "Which doors opened after hours from 2026-11-01 to 2026-11-07?" vs Reports `doors.after_hours`: same owner, `analytics.execute("doors.after_hours", ...)` in `answers.py` and the analytics route. Samples: chat (all buildings, 11-01..11-07, `p2_chat.json`) 0 rows, PARTIAL/UNKNOWN; Reports (`analytics_doors.json`, all buildings, 10-13..12-13) 0 rows, PARTIAL/UNKNOWN, same limitation codes. Scopes differ, so equal values are not proof. Needs one run of each with identical dates.
2. "Which devices went offline most often ...?" vs Reports `devices.offline_frequency`: same mechanism as 1. No chat sample exists; Reports sample has 2 rows for 10-13..12-13. Unverified.
3. "Are there any open incidents?" vs Overview card `open_incidents` / Incidents list: chat counts `incidents WHERE status <> 'resolved'` (`chat_reads.py`, own SQL, no building/system scope) and the Overview card counts the same table but scoped by building/system and by the caller's allowed systems. Equal only for an unscoped Administrator with all filters off; samples cannot show it (Incidents sample has 5 of 19 rows, one open, no chat reply sample).
- BACKEND GAPS (not worked around in the frontend): (a) "How many alerts" in chat counts the `alerts` table from `NOW() - hours`, all severities; Overview `alerts_raised` counts `event_records` with severity warning/critical anchored at the latest stored record. Different source, definition and time anchor, so these numbers can differ by design. (b) Chat's alert, incident, camera and temperature answers run Chat's own SQL (`chat_reads.py`, "transitional, O2"), not the canonical services used by Dashboard/Reports. (c) Only the two analytics tools (doors, offline devices) share the canonical service.

### MANUAL TEST CHECKLIST: Chat (real backend unless noted; nothing is tagged verified until reported back)
1. Suggested questions load from the API and each can be picked and sent.
2. Free question and follow-up work; the follow-up request body carries `session_state` exactly as the previous reply returned it (Network tab). `?mock=` default: `mock_turns` in the answer increments.
3. `?mock=slow`: send, press Cancel; the question returns to the composer, no answer or error appears, sending again works.
4. Out-of-scope question (e.g. "what is the weather"): honest RULES reply, marked insufficient. `?mock=rules` shows the same.
5. `?mock=error`, `?mock=slow`, `?mock=forbidden`, `?mock=unavailable` each show a readable message, never raw JSON or server text.
6. Enter sends; Shift+Enter adds a newline; Enter during IME composition does nothing.
7. `?mock=arabic` and `?mock=long`: RTL answer, long unbroken text wraps, `<script>` text appears as text, sources collapse.
8. Reload: the conversation is gone; nothing in localStorage/sessionStorage except the existing mock variant key.
9. Equivalent Chat and Dashboard/Reports questions: compare per the parity list above (same building, hours/dates).
10. Role without `chat.use`: input and Send disabled with explanation, no `/chat` or `/chat/questions` request in Network.
11. Double-click Send / hold Enter: exactly one `POST /chat`; a failed request is not retried automatically.
12. Model down (Ollama stopped): answer states the fallback; limitations and `tool_routing` are shown.

## Stage 3d: Auth is REAL by default
- `auth` is a real-by-default module (`src/mocks/mode.ts`). A mock session exists ONLY under `?mock=<variant>` (remembered for the browser session, `?mock=` clears) or `VITE_MOCK_MODULES=auth`. The "Mock data" badge on Login, the public pages and Account shows only then.
- Evidence: `contract/samples/real/auth_me.json` (match). No sample exists for login, forgot, reset or accept responses or for their errors: bodies are not read; error codes and statuses come from `docs/frontend-contract.md` (code-derived, NOT sampled). OpenAPI has `LoginRequest` only; forgot/reset/accept have no body schema.

| Module | Screen / action | Endpoint | State |
|---|---|---|---|
| auth | session read (guard, user menu, permissions) | GET /auth/me | real, sample-verified; null `display_name` tolerated (falls back to email) |
| auth | Login | POST /auth/login `{email, password}` | real, NOT verified. 401/422 share one message; 429 waits the server's `Retry-After`; no retry |
| auth | Logout | POST /auth/logout | real, NOT verified. Clears the cache and reloads to `/login` |
| auth | Forgot password (+ Account "Email me a reset link") | POST /auth/forgot-password `{email}` | real, NOT verified. Same neutral message for 202, 503, other 4xx and 5xx; only 429 (server `Retry-After`) and a network failure differ |
| auth | Reset password `#token=` | POST /auth/reset-password `{token, password}` | real, NOT verified |
| auth | Accept invite `#token=` | POST /auth/accept-invite `{token, password}` | real, NOT verified |
| auth | Account profile | GET /auth/me | real, sample-verified |
| auth | Account change password | POST /auth/change-password | real; 200 typed (`AuthStatusResponse`), request body and error codes from the backend docs, NOT sample-verified; form enabled in real mode |

Behavior:
- Fragment token: read once, `history.replaceState` removes it on mount, kept only in component state, sent only in the matching POST body. It is cleared after success or `ACCOUNT_TOKEN_INVALID`; it is KEPT after errors the user can fix with the same link (password policy 422, 429, network, 5xx). Open question: the server may consume the token even on a policy error (unknown).
- No invented cooldown anywhere: the only waits are the server's `Retry-After` on a 429 (a 429 without it shows a message and no countdown). A `Retry-After` on a 202 cannot be read (the client reads bodies only); unverified.
- Errors: `AUTH_PASSWORD_POLICY` and any 422 show the server message on the password field; other 4xx show the server message in the form; 5xx show a generic text. Login never shows server text.
- Password fields clear after every attempt (Login, Set password). Change password clears all three after success, and only the current password after a wrong-current 403. Show/hide on all; `autocomplete` is `current-password` / `new-password`.
- 401 handling (`client.ts`): login, logout, me, forgot, reset and accept 401s are form answers (no redirect); a change-password 401 is an expired session and redirects like any other. Any other 401 clears all non-auth queries and goes to `/login?next=...` once; Login and the public pages never redirect to themselves.
- Mock variants: `success` (default), `wrong` (login 401; change-password 403 AUTH_CURRENT_PASSWORD_INCORRECT), `locked`, `notlocal`, `session` (change-password only), `ratelimit` (429, Retry-After 20; also blocks mock login), `policy`, `invalid` (token), `unavailable` (forgot 503, shows the neutral message), `slow`, `restricted`, `managed`.

### MANUAL TEST CHECKLIST: Auth and Account (real backend unless noted; writes are not tagged verified until reported)
1. Login OK: lands on the page in `?next=` or `/`; button disabled while pending; one `POST /auth/login`.
2. Wrong password, MAX TWICE (lockout risk): the same generic message, no field named, password field emptied and focused, no automatic retry, no request loop.
3. `?mock=ratelimit` on Login: message with a countdown, button disabled until it ends. Against the real server, a 429 (if you ever see one) must use its `Retry-After` and nothing else.
4. Logout from the user menu: back on `/login`, Back button does not reopen the app, no stale data after signing in as another user.
5. Session expiry (delete the `anzma_session` cookie, then click anything): one redirect to `/login?next=...`, no loop, no flash of data.
6. Forgot password with a KNOWN and an UNKNOWN email: identical UI and text; `POST /auth/forgot-password` returns 202 in both (Network tab). Send again twice quickly: any 429 shows its server wait; nothing else differs. No SMTP in dev: no email arrives.
7. Reset with a token from the admin password-reset response (DevTools only, never paste it elsewhere): open `/reset-password#token=...`; the fragment is gone from the address bar immediately; set a password of 12+ characters; lands on Login with the notice; the new password works. Reuse the same link: "This link cannot be used".
8. Reset with an invalid token: "This link cannot be used" with a "Request a new link" button. Open `/reset-password` with no fragment: "invalid or incomplete" state.
9. Policy: password under 12 (client text), over 256, and one the server rejects (if any): readable text under the field, fields emptied.
10. Accept invite with the token from the invitation response (`/accept-invite#token=...`): same fragment removal; after success sign in with the new password. Invalid token: invite-specific message.
11. The token never appears in the address bar after load, History, console, local/sessionStorage, Network URLs (only the POST body) or toasts.
12. Account (`/account`): display name, email and roles match `/auth/me`; a null name shows a dash.
13. Account, real mode (NOT yet run against the backend): the Change password form is enabled. Success shows "Your password was changed. Your other devices were signed out." and clears the fields; a second device is signed out, this one stays. Wrong current: field error, current field cleared. Short new password: error on the new field (client, then server 422). Same as current: server 422 message. Locked: 429 message with countdown.
14. Account "Email me a reset link": the neutral message appears; disabled while pending; no account detail revealed.
15. `/account?mock=success`: the form works (wrong current via `?mock=wrong`, policy via `?mock=policy`, 429 via `?mock=ratelimit`); `?mock=managed` shows the managed note; `?mock=` returns to real.
16. Keyboard: Tab order, Enter submits, show/hide toggle reachable and announced, errors announced and focused. RTL and dark mode: layouts mirror, no hard-coded colors, email/password fields stay LTR.


## Overview KPI change (2026-12-13)

- `critical_alerts` is now labelled "Critical events" by the server (key, value and event_records source unchanged). A new card `open_critical_alerts` ("Open critical alerts": `alerts` rows, critical, open/acknowledged, no time window, scoped like the Alerts list) is added to `/dashboard/overview`. The frontend shows server `label`/`value`/`definition`; only `kpiFormat.ts` knows the key (lead row + critical rail) and `mocks/dashboard_overview.json` carries both cards.
- Not done: `contract/samples/**` are captured responses and still show the old label and no new card; re-capture with `scripts/capture-samples.mjs` against a live backend. `contract/openapi.json` needs no change (KPI cards are a generic `{key,label,value,unit,definition,sub}` list).
- Manual check: with an open critical alert, Overview shows "Open critical alerts" >= 1 with a red rail while "Critical events" follows the window; acknowledge/resolve the alert and only the first card changes after refetch.

## Stage 3e: alertsWrites (Run detection and Explain)
`alertsWrites` is in `MIGRATED` (`src/mocks/mode.ts`). Any `?mock=` state or `VITE_MOCK_MODULES=alertsWrites` serves the write mock, and so does a mocked `alerts` module (mock ids must never reach the real backend). The mock sends no request and writes nothing; extra states: `?mock=busy` (409), `unavailable` (503), `error` (500), `forbidden` (403), `fallback` (model down, rule-built answer), `rules` (nothing explained), `slow` (3 s).

| Action | Endpoint | Permission | Behaviour |
|---|---|---|---|
| Run detection | POST /alerts/run (no `hours`: server default window) | `alerts.run_detection` | Page header button. Confirm dialog says it creates alerts and incidents in the database; Cancel has focus. While running: spinner and text, both buttons disabled, Esc/overlay cannot dismiss. Result: detected, new_alerts, incidents_created, alerts_attached, window, limitations as returned. Then invalidates `alerts`, `dashboard overview` and `incidents` keys. |
| Explain | POST /alerts/{id}/explain?use_llm=true | `alerts.explain` | Button in the drawer's Explanation section; the same button becomes Cancel while running (focus stays). Result replaces the stored explanation on screen as plain text (`SafeValue`, no HTML); the server also stores it (`persist`), so the alert detail is refetched. |

- Gating: `usePermissions()`. A missing permission disables the button with the standard tooltip BEFORE any request. The server remains the authority (403 shows a plain message).
- Error mapping (`api/alertWriteErrors.ts`, server text never shown): 403/401 forbidden, 409/423/429 busy, 404 not found, 400/422 invalid, 5xx unavailable, status 0 network. A failed Run says it is unknown whether it completed (the request may have reached the server) and to check the alert list.
- Explain outcomes by `ai_source`: `llm` = shown normally; `fallback` = note "model not available, built from stored evidence by fixed rules"; `rules` = note "no explanation could be produced". A transport/5xx failure shows "Explanation unavailable" with a plain reason and "Explain again".
- Cancel stops the request in the browser only. The backend has no cancel endpoint, so it may still finish and store its explanation; the cancelled note says so.
- Not offered: the `hours` parameter of Run detection.
- Not verified here: nothing was run against a live backend or in a browser. The route's real 503/409 bodies, whether the local model is running, and the duration of a real run are untested.

### MANUAL TEST CHECKLIST: alertsWrites (BACK UP THE DATABASE FIRST; both actions write)
0. Backup: `pg_dump` the `anzma` database. Note alert, incident and audit counts before you start.
1. Explain on one alert: open `/alerts?alert=ID`, click "Explain this alert". Network: ONE `POST /alerts/ID/explain?use_llm=true`, then one `GET /alerts/ID`. Spinner shows; the text appears as plain text; the meta line shows the source (llm/fallback).
2. Cancel an Explain: click Explain, then Cancel (same button) before it ends. The request shows as cancelled, the "Cancelled" note appears, focus stays on the button, no error toast. Close the drawer during a run: the request is cancelled, nothing breaks.
3. Model unavailable: stop Ollama and Explain again: the fallback note (or "Explanation unavailable"), never a raw error or stack text.
4. Run detection once: note the alert counts, click "Run detection". The dialog says it creates alerts in the database; Cancel has focus; Esc cancels before confirming. Confirm: spinner, buttons disabled, Esc does nothing. The result shows counts. Close, then compare: alert list total, Overview KPIs and Incidents changed by exactly the reported `new_alerts` / `incidents_created`. Run a second time: `new_alerts` is 0 (safe to repeat).
5. Audit log (`/admin/audit`): only the expected entries for these two actions; no other writes.
6. Restricted user (role without `alerts.run_detection` and `alerts.explain`): both controls are disabled with the tooltip (hover and keyboard focus), and Network shows NO request when clicking them.
7. Mock states: `?mock=slow`, `busy`, `unavailable`, `error`, `forbidden`, `fallback`, `rules`: each shows its message; the badge shows; nothing is written (no POST in Network); `?mock=` clears it.
8. Keyboard: Tab to "Run detection", Enter opens the dialog, focus is inside it and stays inside, Esc closes, focus returns to the button; after a result focus is on Close. In the drawer, Tab to Explain, Enter starts, Enter/Space cancels.
9. RTL and dark mode: dialog, stat rows, drawer and notes mirror and stay legible; dates stay readable.
10. Screen reader: progress, result and errors are announced (one polite/assertive region each).
Nothing here is tagged verified until reported back.

## Stage 3f: mock mechanism cleanup (Task 10)
There is no global mock flag any more. `VITE_USE_MOCKS` is removed (code, `.env.development`, docs); setting it does nothing. `isMock(module)` in `src/mocks/mode.ts` is the only switch and returns false in a production build.

A module serves a mock only when (dev build only):
1. the URL has `?mock=<state>`: remembered for the browser session, `?mock=` clears it. A forced state applies to EVERY module at once, including `auth` (that is the only way a mock session exists), or
2. `VITE_MOCK_MODULES=a,b` is set (explicit dev override, e.g. in `.env.development.local`): only the listed modules are mock.

The "Mock data" badge (`MockBadge`, `module` now required) appears only when `isMock(module)` is true for the screen's own module. Overview shows it when `overview` or `dashboardBuilder` is mock.

| Module | Switch name | Screens / hooks |
|---|---|---|
| audit | `audit` | Audit log |
| roles | `roles` | Roles |
| users | `users` | Users, invitations |
| dashboardBuilder | `dashboardBuilder` | Overview layout, catalogue, Customize save/restore |
| overview | `overview` | Overview figures, trends (+ filter options together with `equipment`) |
| equipment | `equipment` | Equipment |
| alerts | `alerts` | Alerts list/detail, alert socket |
| alertsWrites | `alertsWrites` | Run detection, Explain (also mocked when `alerts` is mocked, so no real write hits a mock list) |
| incidents | `incidents` | Incidents list, detail, evidence, status |
| freshness | `freshness` | Freshness, data gaps, source liveness |
| analytics | `analytics` | Reports |
| chat | `chat` | Chat |
| auth | `auth` | Login, logout, session, forgot/reset/accept, Account, change password |

No silent fallback: every `mock*` call in `src/api/hooks` and `socket.ts` sits behind `isMock(...)`; the real branch only calls `request()`. The only `.catch` in a hook (`useMe`) maps 401 to "signed out" and rethrows everything else. A failed real request shows the screen's error state, never mock data.

## State of the frontend (end of Task 10)
Evidence tags: SAMPLE = a real capture in `contract/samples/` was compared with our types; CODE = derived from OpenAPI / backend code / docs, no real response seen; UNVERIFIED = not exercised against a live backend. Nothing here was run in a browser by this task.

- Checked by build: `npm run build` (tsc project build including `src/api/contractChecks.ts`, then vite) and `npm run lint` (oxlint) pass. The contract checks prove our types fit the OpenAPI schemas, not that the backend returns those values.
- SAMPLE (read endpoints): `/auth/me`, dashboard overview, trends, equipment-health, filters, widgets, layout; alerts list and detail (OPEN and RESOLVED); incidents list, detail, evidence envelope; freshness, data-gaps; analytics execute envelope and offline-frequency rows; chat reply envelope. Samples are small (typically 5 rows, one building and system, one time window).
- CODE only (writes, no response captured): Login, logout, forgot/reset/accept, change-password; user edit/access/invite/resend/revoke/disable/delete; role create/update/delete; dashboard layout save and restore-default; incident Acknowledge/Resolve; alert Run detection and Explain (types fit OpenAPI, behavior not run live).
- UNVERIFIED liveness items: source liveness item shape (the sample had `total: 0`; the tab says "Format not verified"), liveness filtering by system type (the endpoint has none), the alert socket against a live server (reconnect, revoked token).
- UNVERIFIED analytics edge cases: `doors.after_hours` row shape, large or truncated results, long date ranges, partial-data evidence, and CSV opened in Excel.
- UNVERIFIED data variety: statuses other than the sampled ones (`acknowledged` incidents, non-`open` gaps, other gap causes), alert/incident event rows (all sampled had `events: []`), `recommended_actions` items, layout `source: "user"`, error codes of the write endpoints beyond what OpenAPI lists.
- Still DRAFT by design: `enabledModules` on `/auth/me` (not in OpenAPI), the GET /widgets-based sizes and titles (frontend maps), incident status response shape. Permission gating of Export (`reports.export`) is not wired.
- Next: run the per-module manual checklists above against a live backend (database backup first for the write ones) and tag results.
