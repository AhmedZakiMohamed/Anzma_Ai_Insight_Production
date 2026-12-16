// Mock public account endpoints (dev only, module `auth`). Error codes and statuses come from the verified backend facts in
// docs/frontend-contract.md; success bodies of the public endpoints are unknown, so they resolve with nothing.
// The AUTH_PASSWORD_POLICY text below is placeholder copy standing in for the server's message.
// Variant switch (?mock=..., remembered for the session; `?mock=` clears it): ?mock=success (default) | invalid | policy | ratelimit | slow | unavailable
//   invalid      ACCOUNT_TOKEN_INVALID on reset/accept      policy       422 AUTH_PASSWORD_POLICY on reset/accept
//   ratelimit    429 AUTH_RATE_LIMITED with Retry-After 20  unavailable 503 ACCOUNT_EMAIL_NOT_CONFIGURED on forgot-password
import { ApiError } from '@/api/errors'
import { mockVariant } from './mode'

const mode = () => mockVariant()
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

async function gate() {
  const m = mode()
  await delay(m === 'slow' ? 3000 : 400)
  if (m === 'ratelimit') throw new ApiError(429, 'AUTH_RATE_LIMITED', 'Too many attempts.', 20)
}

export async function mockForgotPassword(): Promise<void> {
  await gate()
  if (mode() === 'unavailable') throw new ApiError(503, 'ACCOUNT_EMAIL_NOT_CONFIGURED', 'Email is not configured.')
}

export async function mockSetPassword(): Promise<void> {
  await gate()
  if (mode() === 'invalid') throw new ApiError(400, 'ACCOUNT_TOKEN_INVALID', 'The link is invalid, expired or already used.')
  if (mode() === 'policy') throw new ApiError(422, 'AUTH_PASSWORD_POLICY', 'Mock policy: the password is too common. Choose a less predictable one.')
}

// POST /auth/change-password (real contract: 200 { status: "changed" }). ?mock=wrong | policy | locked | notlocal | session | ratelimit | slow | success (default) | managed
//   wrong  403 AUTH_CURRENT_PASSWORD_INCORRECT   policy  422 AUTH_PASSWORD_POLICY   locked  429 AUTH_ACCOUNT_LOCKED Retry-After 900
//   notlocal  403 AUTH_PASSWORD_NOT_LOCAL   session  401 AUTH_INVALID   ratelimit  429 Retry-After 20   managed  /auth/me returns auth_provider "oidc" (no form)
export async function mockChangePassword(): Promise<{ status: string }> {
  await gate()
  if (mode() === 'wrong') throw new ApiError(403, 'AUTH_CURRENT_PASSWORD_INCORRECT', 'Current password is incorrect.')
  if (mode() === 'policy') throw new ApiError(422, 'AUTH_PASSWORD_POLICY', 'Mock policy: the password is too common. Choose a less predictable one.')
  if (mode() === 'locked') throw new ApiError(429, 'AUTH_ACCOUNT_LOCKED', 'Too many failed attempts. Try again in about 15 minute(s).', 900)
  if (mode() === 'notlocal') throw new ApiError(403, 'AUTH_PASSWORD_NOT_LOCAL', 'This account does not use a local password.')
  if (mode() === 'session') throw new ApiError(401, 'AUTH_INVALID', 'Bearer credentials are invalid.')
  return { status: 'changed' }
}
