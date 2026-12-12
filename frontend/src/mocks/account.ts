// Mock public account endpoints (VITE_USE_MOCKS=true). Error codes and statuses come from the verified backend facts in
// docs/frontend-contract.md; success bodies are unknown, so success resolves with nothing.
// The AUTH_PASSWORD_POLICY text below is placeholder copy standing in for the server's message.
// URL switch (reload after changing it): ?mock=success (default) | invalid | policy | ratelimit | slow | unavailable
//   invalid      ACCOUNT_TOKEN_INVALID on reset/accept      policy       422 AUTH_PASSWORD_POLICY on reset/accept
//   ratelimit    429 AUTH_RATE_LIMITED with Retry-After 20  unavailable 503 ACCOUNT_EMAIL_NOT_CONFIGURED on forgot-password
import { ApiError } from '@/api/errors'

const mode = () => new URLSearchParams(window.location.search).get('mock')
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

// DRAFT POST /auth/change-password (docs/draft-shapes.md). ?mock=wrong | policy | ratelimit | slow | success (default) | managed
//   wrong  401 AUTH_INVALID_CREDENTIALS   policy  422 AUTH_PASSWORD_POLICY   ratelimit  429 Retry-After 20
//   managed  /auth/me returns auth_provider "oidc" (no form)
export async function mockChangePassword(): Promise<void> {
  await gate()
  if (mode() === 'wrong') throw new ApiError(401, 'AUTH_INVALID_CREDENTIALS', 'Invalid credentials.')
  if (mode() === 'policy') throw new ApiError(422, 'AUTH_PASSWORD_POLICY', 'Mock policy: the password is too common. Choose a less predictable one.')
}
