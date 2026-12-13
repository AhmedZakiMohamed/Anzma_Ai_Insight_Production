// Per-module mock switch. A module in MIGRATED is REAL by default; it serves a mock only when:
//   1. the URL has ?mock=<state> (remembered for the browser session, so the mock survives navigation; `?mock=` clears it), or
//   2. VITE_MOCK_MODULES lists it (dev only, comma separated, e.g. VITE_MOCK_MODULES=audit,roles).
// A module that is not migrated yet follows the global VITE_USE_MOCKS. Production builds never serve mocks.
import { USE_MOCKS } from '@/mocks'

export type MockModule = 'audit' | 'roles' | 'users' | 'dashboardBuilder' | 'analytics'
/** Move a module here when it goes real. */
const MIGRATED: readonly MockModule[] = ['audit', 'roles', 'users', 'dashboardBuilder', 'analytics']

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
  if (!MIGRATED.includes(module)) return USE_MOCKS
  return mockVariant() !== null || envModules.includes(module)
}
