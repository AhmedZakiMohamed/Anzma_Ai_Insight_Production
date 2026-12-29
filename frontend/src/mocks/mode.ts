// Per-module mock switch. Every module is REAL by default; it serves a mock only when:
//   1. the URL has ?mock=<state> (remembered for the browser session, so the mock survives navigation; `?mock=` clears it), or
//   2. VITE_MOCK_MODULES lists it (explicit dev override, comma separated, e.g. VITE_MOCK_MODULES=audit,roles).
// There is no global mock flag. Production builds never serve mocks.

export type MockModule = 'audit' | 'roles' | 'users' | 'dashboardBuilder' | 'analytics' | 'equipment' | 'alerts' | 'overview' | 'freshness' | 'incidents' | 'chat' | 'auth' | 'alertsWrites' | 'teams' | 'tickets'
const KEY = 'anzma_mock_variant'

/** The forced mock state (`error`, `slow`, `empty`, ...) or null. Reading it persists a ?mock value for the session. */
export function mockVariant(): string | null {
  if (!import.meta.env.DEV) return null
  const q = new URLSearchParams(window.location.search)
  if (q.has('mock')) {
    const v = (q.get('mock') ?? '').trim()
    if (v) sessionStorage.setItem(KEY, v)
    else sessionStorage.removeItem(KEY)
  }
  return sessionStorage.getItem(KEY)
}

const envModules = (import.meta.env.VITE_MOCK_MODULES ?? '').split(',').map((m: string) => m.trim()).filter(Boolean)

/** True when this module's data comes from src/mocks right now. */
export function isMock(module: MockModule): boolean {
  if (!import.meta.env.DEV) return false
  return mockVariant() !== null || envModules.includes(module)
}
