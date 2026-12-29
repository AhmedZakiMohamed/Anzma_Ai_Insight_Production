# Anzma Insight design system

Calm control-room instrument panel for operators who scan for long periods. Cool slate neutrals, deep teal primary; saturated color is reserved for state. State is never color alone: every state has an icon and a text label. Signature element: the **severity rail**, a 3px inline-start edge (`border-s`) on rows and cards that encodes severity or health. Flat surfaces, 1px borders, no gradients, shadows only on overlays.

## 1. Tokens
Defined once in `src/styles/tokens.css` as CSS variables (light default, dark via `.dark` on `<html>`), mapped into Tailwind and shadcn. **No hex values anywhere else.**

| Token | Light | Dark |
|---|---|---|
| bg / surface / surface-2 | #F3F5F7 / #FFFFFF / #EBEEF2 | #12171D / #1A2129 / #3c444e |
| border / border-strong | #D5DBE2 / #AEB8C4 | #2F3A46 / #4A5766 |
| text / text-muted | #16202B / #55616F | #E6EBF0 / #9AA7B5 |
| primary / primary-fg | #0B6E75 / #FFFFFF | #3FB6BD / #0B1A1C |
| critical (fg, bg) | #B42318, #FDECEA | #FF8A80, #3A1816 |
| warning | #8F5200, #FDF1DC | #F2B35E, #35260F |
| info | #1D5FA8, #E6F0FB | #7DB4F0, #14263A |
| ok | #1B7A3E, #E5F5EA | #6FD08F, #13301D |
| stale | #6B4FA3, #F0EBF9 | #B9A4EA, #2A2140 |
| offline | #5B6573, #ECEFF2 | #A3AEBB, #262E37 |
| focus ring | primary, 2px, 2px offset | same |

Foreground/background pairs must meet 4.5:1; verify at build time and when changing tokens.

- **Type:** IBM Plex Sans only, self-hosted via `@fontsource` (no CDN). Tabular figures on all data. Scale: 12 / 13 (table body) / 14 (UI default) / 16 (prose, chat) / 20 (page title) / 28 (KPI value). Weights 400, 500, 600. Line-height 1.4 UI, 1.55 chat. Sentence case; no all-caps labels.
- **Spacing:** 4px base; use 4/8/12/16/24. Table rows 36px, compact 28px.
- **Radius:** 4px controls and badges, 6px panels, full only for pills.
- **Elevation:** none on content; one `shadow-overlay` for popovers, dialogs, toasts.
- **Motion:** only in response to user action, plus a brief highlight on a newly arrived live alert. Respect `prefers-reduced-motion`.

## 2. Domain mapping
Casing is normalized once in `src/api/normalize.ts` (alerts are UPPERCASE, incidents lowercase). Components use the normalized lowercase domain values and never compare raw casing.

| Enum | Color | Icon (lucide) | Badge style |
|---|---|---|---|
| Severity `CRITICAL` | critical | OctagonAlert | solid fill, light text |
| Severity `WARNING` | warning | TriangleAlert | tinted bg, colored text, border |
| Severity `INFO` | info | Info | tinted bg, colored text |
| Status `OPEN` / `open` | **neutral strong** (text, border-strong); never a severity color | CircleDot | outline pill, 1.5px border |
| Status `ACKNOWLEDGED` / `acknowledged` | primary | Eye | tinted pill |
| Status `RESOLVED` / `resolved` | ok | CheckCircle2 | muted pill; final |
| Health `CRITICAL` / `WARNING` / `OK` / `UNKNOWN` | critical / warning / ok / offline | OctagonAlert / TriangleAlert / CircleCheck / CircleHelp | StatusPill |
| Freshness `FRESH` | ok | Radio | dot + label |
| Freshness `STALE` | stale | Clock | dot + label |
| Freshness `MISSING` | offline | WifiOff | dot + label |
| Freshness `UNKNOWN` | offline | CircleHelp | dot + label |
| Detection `THRESHOLD` / `ANOMALY` | neutral | Gauge / Activity | plain text + icon |

- **Exception, Equipment table rows:** `OK` rows draw no severity rail (only critical, warning and unknown rows do), so the rail marks the exceptions. The green pill and its "OK" text label still carry the state. The `OK` rail on SystemHealthStrip cells is unchanged.
- Status and severity must never be confused: severity uses the critical/warning/info family, status uses neutral/primary/ok.
- `healthy_assets_pct.status_counts`: `no_data` and `unknown` use offline tokens.
- Source liveness reuses freshness tokens until its per-item shape is sampled.
- `snapshot_stale: true` shows a page-level StaleBanner.
- Every dashboard view shows an "as of" stamp from `window.to` (latest stored record, not wall clock).
- Incident flow is a 3-step stepper; only the next valid action is enabled. **Acknowledge** is immediate. **Resolve** opens a confirm dialog stating it is final. All actions are disabled with an explanatory tooltip on 403. The action name is the same in the button, dialog and toast ("Acknowledge" → "Acknowledged").

## 3. Component inventory
**shadcn base:** Button, Input, Select, Popover, Command, Tabs, Table, Badge, Card, Dialog, AlertDialog, Sheet, Tooltip, Sonner toast, Skeleton, ScrollArea, Switch, DropdownMenu, Pagination, Breadcrumb.

**Custom** (`src/components/`):
- `ui/`: SeverityBadge, StatusPill, FreshnessDot, SeverityRail, AsOfStamp, RelativeTime
- `data/`: KpiCard, DataTable (server paging, sticky header, rail per row), TrendChart (Recharts, token colors), BarList, SystemHealthStrip (the five systems as one band; the Overview's memorable element)
- `filters/`: FilterBar (system, building, hours; state kept in URL), ColumnFilter
- `alerts/`: LiveAlertFeed, AlertRow, EvidencePanel (facts, thresholds, events, explanation)
- `incidents/`: IncidentTimeline, IncidentStatusStepper, ResolveConfirmDialog
- `chat/`: ChatPanel, SuggestedQuestions, SourceList, GroundingNote
- `states/`: LoadingSkeleton (matches layout), EmptyState (says what to do next), ErrorState (shows `detail.message`, Retry), ForbiddenState, StaleBanner, ConnectionBadge (live / reconnecting / offline)

Every screen handles loading, empty and error states.

## 4. Shell and screens
**Shell:** collapsible left rail; top bar with FilterBar, ConnectionBadge, theme toggle, user menu; right Sheet for chat and details. Nav groups: Operate (Overview, Alerts, Incidents), Assets (Equipment, Data freshness), Assist (Chat, Analytics), and a bottom Administration group (Users, Roles, Audit log, Connectors). Nav items take an optional `requiredPermission`; until /auth/me exposes permissions all items show and ForbiddenState handles 403. The dashboard builder is a "Customize" action on Overview, not a page. Admin (users, roles, audit, connectors, plus public accept-invite and reset-password) is built mock-first in v1; its shapes are DRAFTS documented in docs/draft-shapes.md, never in frontend-contract.md.

| Route | Purpose | Endpoints |
|---|---|---|
| `/login` | sign in | POST /auth/login |
| `/` | KPIs, system health, trends, incident bars | dashboard/filters, summary, overview, trends |
| `/alerts` | live list, filters, detail drawer | /alerts, /alerts/{id}, /alerts/{id}/explain, /api/v1/alerts/stream(+/latest), Socket.IO |
| `/incidents` | grouped incidents, acknowledge/resolve | /incidents, /incidents/{id}, /evidence, /status |
| `/equipment` | asset health table | dashboard/equipment-health |
| `/freshness` | freshness, source liveness, open gaps | /api/v1/freshness, sources/liveness, data-gaps |
| `/chat` | operator assistant (also as side Sheet) | /chat/questions, POST /chat |
| `/analytics` | analytics queries | POST /api/v1/analytics/execute |
| `/admin/users`, `/admin/roles`, `/admin/audit`, `/admin/connectors` | administration (mock-first, draft shapes) | /admin/* |

Screens whose response shapes are still unknown (incident detail/evidence, status response, explain, liveness items, login) wait for samples; do not guess shapes.

## 5. Folder structure
```
src/
  api/         client.ts  errors.ts  keys.ts  normalize.ts  socket.ts  models/  hooks/
  components/  ui/ data/ filters/ alerts/ incidents/ chat/ states/
  features/    auth/ overview/ alerts/ incidents/ equipment/ freshness/ chat/   (route pages)
  lib/         format.ts  i18n.ts  theme.ts
  styles/      tokens.css  globals.css
```

## 6. API and query conventions
- One `request` function in `src/api/client.ts` with `credentials: "include"`. Components never call fetch.
- Errors parse `{detail:{code,message}}` into one `ApiError` (status, code, message). 401 clears auth and redirects to `/login?next=`; 403 renders ForbiddenState or disables the action.
- Query keys come from a factory in `keys.ts`: `alerts.list(filters)`, `alerts.detail(id)`, `incidents.list(filters)`, `dashboard.overview({hours,system_type,building})`, `auth.me`. No ad-hoc key arrays.
- Defaults: staleTime 30s; no retry on 4xx; keep previous data while paging or changing filters.
- Mutations: the incident status change invalidates incidents and alerts, then toasts the result; errors toast `message`.
- Auth guard: wrap the router with the `auth.me` query. Skeleton while loading, redirect on 401. Permissions from `/auth/me` drive nav and action state once its shape is confirmed.
- System type codes differ: `dashboard/filters` returns DB codes (`NETWORKING`, `ACCESS_CONTROL`), others use UI codes (`NETWORK`, `ACCESS`). Mapping lives in `normalize.ts`.
- Filters (system, building, hours 1–168, default 24) live in the URL and feed the query keys.

## 7. Vite dev proxy and SPA route collision
SPA routes (`/`, `/alerts`, `/incidents`, `/chat`, `/admin`) share names with backend paths, and the backend also serves an old dashboard at `/` and `/dashboard`.
- **Rule:** every proxy entry uses a `bypass` function that returns `/index.html` when the request `Accept` header includes `text/html`. Only fetch/XHR calls (JSON) reach the backend; browser navigations and reloads get the SPA.
- Proxied prefixes: `/auth`, `/api`, `/dashboard`, `/alerts`, `/incidents`, `/chat`, `/ask`, `/admin`, `/teams`, `/tickets`, plus `/` handled only via the same rule (no bare `/` proxy for HTML).
- `/socket.io` is proxied with `ws: true` and `changeOrigin: false` (the backend rejects the connection when Host and Origin differ), no bypass.
- All requests stay same-origin so the `anzma_session` cookie works.
- **Production reverse proxy must apply the same rule:** requests with `Accept: text/html` on these paths serve the SPA `index.html`; everything else routes to the backend. `/socket.io` needs WebSocket upgrade enabled. Alternative if the backend can be changed: serve the API under one prefix and remove the collision.

## 8. Live-alert flow
1. `GET /api/v1/alerts/stream/latest` gives `latest_event_id`.
2. Page `GET /api/v1/alerts/stream?after_id=&limit=200` (oldest first) until `has_more` is false.
3. Connect `socket.io-client` same-origin (cookie auth, default path `/socket.io`).
4. Merge each `new_alert` into the alerts query cache by `id` (dedupe, newest first); the arrival gets a brief highlight.
5. On reconnect, repeat the backfill from the last seen id before resuming merges.
6. One socket lives in a provider; ConnectionBadge shows live / reconnecting / offline. If the server revokes the socket (no `alerts.view`), show ForbiddenState and stop retrying.
7. New critical alerts are announced through an `aria-live` region.

## 9. RTL-readiness (do now)
- Logical utilities only: `ms-`, `me-`, `ps-`, `pe-`, `start-`, `end-`, `border-s`, `text-start`. Never `left`/`right`/`ml`/`pl`. The severity rail is `border-s`.
- `<html>` carries `lang` and `dir`, driven by one setting.
- All UI strings go through `t()` in `lib/i18n.ts` with an English catalog; no string literals in components.
- Directional icons (chevrons, arrows) use a flip-in-RTL helper.
- Dates and numbers via `Intl` with the active locale; timestamps, IDs and chart plots stay `dir="ltr"`.
- Add IBM Plex Sans Arabic later through `@fontsource` as a fallback in the same font stack; do not hardcode a Latin-only stack.

## 10. Build order
Each slice is usable on its own; run build and lint after each.
1. Tokens, fonts, shell, login and auth guard, proxy with bypass, state components.
2. Alerts list and detail drawer (REST only).
3. Live feed: backfill plus Socket.IO.
4. Overview.
5. Equipment, then Freshness and gaps.
6. Incidents with acknowledge and resolve.
7. Chat.
8. Dark mode QA and RTL audit. Admin is deferred past v1.

## 11. Appearance overrides
A per-device preference (Customize mode -> Appearance), stored in `localStorage` as `anzma.appearance.v1:<user_id>` (`:shared` until the user is known). Never sent to the backend; independent of layout Save/Cancel; `layout.theme` and the light/dark/system mode (`lib/theme.ts`, shared by ThemeToggle and the panel) are untouched. Reset removes the record and keeps the mode.
- **Inputs:** accent (8 named presets or custom hex) and surface brightness (5 steps, +-0.025 OKLCH lightness each). Everything is derived in `src/lib/appearance/generate.ts` (the only file with hex besides `presets.ts`); the default emits no overrides.
- **Overridable:** `--bg --surface --surface-2 --border --border-strong --text --text-muted --primary --primary-fg`. The focus ring is `var(--primary)`, so it follows the accent. Set as inline style on `<html>`; the pre-paint script in `index.html` applies the stored (pre-generated, whitelisted) values before first paint.
- **Never overridden:** critical, warning, info, ok, stale, offline and their `-bg`, `--chart-*` (charts do not use the accent, so series cannot collapse into it), shadows, radii. Presets avoid red/orange/yellow/green; a custom hex near those hues shows a warning.
- **Contrast rules (AA 4.5:1):** text and muted text on bg, surface, surface-2; the accent on all three (covers the focus ring and accent-colored text); primary-fg on the accent; every status foreground on the shifted surfaces. A failing choice is moved to the nearest passing value (text/accent lightness, or the brightness shift backs off toward default) and the panel says "Adjusted to keep text readable" (aria-live).
- **Check:** `npm run check:appearance` (no framework) sweeps presets and random hexes over all levels and both modes, and fails if the generator's base values drift from `tokens.css`. Run it after changing tokens.
- Primary also marks the Acknowledged status and the "Unsaved" badge, so an accent change recolors those (still with icon and text).
