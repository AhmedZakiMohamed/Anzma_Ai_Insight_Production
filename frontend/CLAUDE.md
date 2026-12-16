# Anzma Insight Frontend

Operations dashboard for building systems (alerts, incidents, equipment health, chat).
Backend: FastAPI at http://localhost:8000 (do NOT read or modify it; it is outside this folder).

## Stack
React + Vite + TypeScript, Tailwind, shadcn/ui, TanStack Query, Recharts, socket.io-client.
Vite dev proxy forwards API calls to the backend (same-origin, so the session cookie works).

## API contract (read these, nothing else about the backend)
- docs/frontend-contract.md : endpoints, shapes, auth, status flows, socket events
- src/api/models/*.ts : response types from real samples
- src/api/types.ts : generated from OpenAPI, huge. Never read it whole; grep for the
  operation or schema you need. Never edit by hand (npm run gen:api).
- Do not guess response shapes. If a type is missing, ask for a new sample.

## Backend facts
- Auth: POST /auth/login sets an HttpOnly cookie (anzma_session). Use credentials: "include". GET /auth/me, POST /auth/logout.
- Incident status flow: open -> acknowledged -> resolved (final), via POST /incidents/{id}/status.
- Live alerts: Socket.IO event "new_alert"; backfill with GET /api/v1/alerts/stream?after_id=.

## Rules
- All API calls live in src/api/ only. Components never call fetch directly.
- Small, reusable components. One design system (tokens in one place); no hardcoded colors.
- Handle loading, empty, and error states on every screen.
- After each task: run build and lint, fix errors before reporting done.
- Do not read node_modules, dist, lockfiles, or contract/samples unless asked.
- Keep answers short; no long explanations of code you wrote.

## Design system
- Read docs/design-system.md before any UI work (domain mapping, components, proxy rule, build order).
- Colors come from tokens in src/styles/tokens.css only; no hex values anywhere else.
- Alert/incident casing is normalized in src/api/normalize.ts; components never compare raw casing.
- Use logical CSS utilities (ms-, ps-, border-s) and t() for strings, for later RTL.
- Commands: `npm run dev` (port 5173), `npm run build` (tsc + vite), `npm run lint` (oxlint), `npm run gen:api`.
- Mocks: every screen is REAL by default; there is no global mock flag. Dev only, per module: `?mock=<state>` in the URL (session-remembered, `?mock=` clears) or `VITE_MOCK_MODULES=a,b`. See `src/mocks/mode.ts` and docs/progress.md (Stage 3f).
