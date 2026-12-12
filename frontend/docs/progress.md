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
