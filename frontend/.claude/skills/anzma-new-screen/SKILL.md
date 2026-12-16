---
name: anzma-new-screen
description: How to add a new list/detail screen (route page with filters, paging, table, drawer) to the Anzma Insight frontend, following the Alerts screen. Use whenever the user asks to build, add, scaffold or wire up a screen, page or route such as Incidents, Equipment, Freshness or Data gaps, or a new table with filters, even if they don't say "screen". Not for Overview/Chat-style screens, which have no template yet.
---

# Add a new screen (Anzma Insight)

Template: the Alerts screen. Mirror it; do not invent conventions. Reference files:
`src/features/alerts/{AlertsPage,useAlertParams,useNewAlerts}.ts(x)`, `src/api/hooks/useAlerts.ts`,
`src/api/{keys,normalize}.ts`, `src/components/{data,filters,states,alerts}/`.
Read `docs/design-system.md` (sections 2, 3, 6, 9) and `CLAUDE.md` before any UI work.

## 1. Learn the contract (no backend reading)
0. If `docs/progress.md` exists, read it. Run `git log -3 -- docs/frontend-contract.md contract/samples`; if either changed recently, say so and ask whether to refresh before building.
1. `grep -n "^###" docs/frontend-contract.md`, then read only your endpoint's section. Check section 3 (enums) and 5 (unknowns).
2. Look for a model in `src/api/models/<endpoint>.ts`. Models come from real samples.
3. Model missing or too thin: open only the one matching file in `contract/samples/` (normally off limits per CLAUDE.md, so say you are doing it). Grep `src/api/types.ts` for the operation; never read it whole or edit it.
4. Shape unknown (contract section 5, or no sample): stop and ask the user for a sample. Never guess fields, enums or casing. Build only the parts that do not depend on it.
5. A field that is null in most records: take the sample from a record that has every field (or ask the user to pick one) before typing the model.

## 2. API layer (all under `src/api/`)
- Models stay raw (`models/`). Add domain types, `normalizeX()` and `xFiltersToQuery()` to `normalize.ts`: it is the only place raw casing (alerts UPPERCASE, incidents lowercase) and system codes (DB vs UI) are translated. Components get lowercase domain values and never compare raw casing.
- Add keys to the `keys.ts` factory (`keys.x.list(filters)`, `keys.x.detail(id)`); no ad-hoc key arrays.
- Hook in `src/api/hooks/useX.ts`: `request<Raw>(path, { query })` from `client.ts`, map through the normalizer, `placeholderData: keepPreviousData` for lists. Components never call fetch.
- Mutations (e.g. incident status) invalidate the related keys and toast the result; errors toast `message`.

## 3. Screen structure (`src/features/<name>/`)
- `use<Name>Params.ts`: all screen state lives in the URL via `useSearchParams` (filters, `limit`, `offset`, density, open drawer id). Parse defensively: `pick(raw, allowed)` for enums, positive-int helpers, fall back to defaults on junk. Export the allowed-value arrays and `PAGE_SIZES` for the page.
- One `update(patch)`: omit defaults from the URL, reset `offset` when a filter or page size changes, and use `replace: true` except for opening the drawer (so Back closes it). Also export `clearFilters` and `active`.
- `<Name>Page.tsx`: `<h1>` via `t()`, `FilterBar` with `FilterSelect`s, one bordered panel holding the states, `DataTable`, `TablePagination`, then the drawer. Keep it composition only; columns go in `components/<name>/<name>Columns.tsx`, detail in a `Sheet`-based drawer opened by `?<name>=ID`.
- Navigation: every new main screen MUST be reachable from the app shell. Register the route in `src/router.tsx` (replace its `PlaceholderPage` if any). If its entry is missing in `src/components/shell/nav.ts`, add it in the right group with an icon, a `t()` label, its route, and an optional `requiredPermission` (the nav hides the item when the permission is known and missing; until `/auth/me` exposes permissions, show all items and rely on `ForbiddenState` for 403).
- Nav groups: Operate (Overview, Alerts, Incidents), Assets (Equipment, Data freshness), Assist (Chat, Analytics), and a bottom Administration group (Users, Roles, Audit log, Connectors) at `/admin/users`, `/admin/roles`, `/admin/audit`, `/admin/connectors` (never `/setup`). The dashboard builder is not a page: it is a "Customize" action on Overview.
- Public pages (login, forgot-password, reset-password, accept-invite) sit outside the shell and get NO nav entry.
- Detail views are drawers or sub-routes of their list screen and have no nav entry.
- Reuse before creating: `SeverityBadge`, `StatusPill`, `SeverityRail`, `RelativeTime`, `DetectionLabel`, `TablePagination`. New components stay small and live in the folder matching `docs/design-system.md` section 3.

## 4. States: every screen, every time
Render all of these inside the panel, using `bare` variants:
- Loading: `q.isPending` -> `TableSkeleton columns={columns.length}` (detail: `LoadingSkeleton`).
- Error: `q.isError && !page` -> `isForbidden(q.error)` ? `ForbiddenState` : `ErrorState` with `onRetry={() => void q.refetch()}`. If data exists and a refetch fails, show `ErrorState` above the table, keep the rows.
- Empty: three distinct cases with their own `t()` copy and a next action: filtered (Clear filters), past the last page (Back to first page), truly empty.
- Paging: dim with `busy={q.isPlaceholderData}`.
- 403 on actions: disable them with an explanatory tooltip.

## 5. Styling
- Colors only from tokens (`src/styles/tokens.css`) via Tailwind token classes (`bg-surface`, `text-muted`, `border-border`). No hex, no raw palette colors, no gradients; shadows only on overlays.
- Severity and status use their own components and the mapping in design-system section 2. Never color alone: icon plus text label.
- Logical utilities only: `ms- me- ps- pe- start- end- border-s text-start`; never `left/right/ml/mr/pl/pr`. Directional icons (chevrons, arrows) get `rtl:rotate-180`, as in `TablePagination`. Timestamps and IDs get `dir="ltr"`; dates and numbers go through `lib/format.ts`.
- Never pass an API value that may be an object or array as a React child. Render unknown or nested values through the shared `SafeValue` (collapsible JSON fallback): an alert's `explanation` is a structured object and once crashed the drawer.
- Sizes: table body 13px, rows 36px (28px compact), 4px spacing grid, sentence case, no all-caps labels.

## 6. Strings
Every user-visible string goes through `t()` / `tf()` (`src/lib/i18n.ts`): add keys to the English catalog first (`page.<name>.title`, `<name>.col.*`, `<name>.empty.*`, `filter.*`, `<name>.table.label`). Dynamic keys (e.g. `severity.${v}`) need every catalog entry they can produce. No string literals in components, including `aria-label`s.

## 7. Keyboard and focus
- Exactly one `primary: true` column per table; its button is the row's keyboard and screen-reader entry point. Row click and that button both call `onRowOpen`.
- Drawer open state is in the URL. On close, return focus to the opening row's button (`tr[data-row-key=...] button`) through `onCloseFocus` and `preventDefault` in `onCloseAutoFocus`.
- Focus ring comes from the token (primary, 2px, 2px offset). Never `outline-none` without a replacement.
- Announce result counts in an `sr-only` `aria-live="polite"` region once the query settles (not while `isFetching`). Table has `aria-label`; header cells `scope="col"`.
- Columns hidden on narrow screens (`hideBelow`) must be reachable in the drawer.
- Motion only on user action; respect `prefers-reduced-motion`.

## 8. Verify (do not start a dev server unless asked)
1. `npm run build` (tsc + vite) and `npm run lint` (oxlint). Fix every error, then report.
2. Check: no hex outside `tokens.css`, no `ml-/mr-/pl-/pr-/left-/right-`, no raw string literals in JSX, no `fetch` outside `src/api/`, no raw-casing comparisons in components.
3. Report in a few lines: files added, endpoints used, any shape you had to ask about. No long code walkthroughs.

## 8b. Modules
- Every new main screen declares its `module` in `nav.ts` (or states that it is always on) and is wrapped in `ModuleGuard` in `router.tsx`.
- Dashboard widgets declare their module in `WIDGET_MODULE` (`src/lib/widgetModules.ts`); screens map to modules in `routeModule` there.
- Cross-screen links must go through the modules hook (`ModuleLink` or `useModules().isModuleEnabled`), never a bare `<Link>`/`navigate` to another module's screen.

## 9. Mock-first mode
Only when the user says the backend is not ready. It overrides section 1.4 ("ask for a sample") only for screens the user explicitly requested in mock-first mode.
- Hooks keep the real signature. Inside: `if (isMock("<module>"))` (add the module to `MockModule` in `src/mocks/mode.ts`) return data from `src/mocks/<name>.ts` (simulate latency; honor `?mock=error`, `?mock=slow`, `?mock=empty`), otherwise call `request()`. Pages never import mocks directly.
- Real sample in `contract/samples/`: build fixtures from it (copy, do not invent fields).
- No sample: the shape is a DRAFT. Record it in `docs/draft-shapes.md`, start the mock file with a "DRAFT, not verified against the backend" header, and never add it to `frontend-contract.md`.
- All raw -> domain mapping stays in `normalize.ts`, so only that file changes when the real shape arrives.
- Show a small "Mock data" badge (via `t()`, dev only) on any screen using mocks.
- Loading, empty, error and forbidden states must all keep working under mocks.

If a reference file or helper named here does not exist, search `src/` for its current location and update this skill instead of guessing.
