// Mock session for VITE_USE_MOCKS=true. Shape is GET /auth/me from docs/frontend-contract.md (no permissions field exists yet).
// Sign out and sign in still work: a sessionStorage flag decides whether the mock session exists.
import type { AuthMe } from '@/api/models/auth_me'

const SIGNED_OUT = 'anzma_mock_signed_out'
const latency = () => new Promise<void>((r) => setTimeout(r, 150))

const MOCK_USER: AuthMe = { kind: 'user', user_id: 1, email: 'operator@example.test', display_name: 'Mock Operator' }

/** Same contract as the real hook: the user, or null when not signed in. */
export async function mockMe(): Promise<AuthMe | null> {
  await latency()
  return sessionStorage.getItem(SIGNED_OUT) ? null : MOCK_USER
}

export async function mockLogin(): Promise<void> {
  await latency()
  sessionStorage.removeItem(SIGNED_OUT)
}

export async function mockLogout(): Promise<void> {
  sessionStorage.setItem(SIGNED_OUT, '1')
}
