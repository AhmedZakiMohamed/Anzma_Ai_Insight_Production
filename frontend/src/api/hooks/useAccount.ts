import { useMutation } from '@tanstack/react-query'
import { isMock } from '@/mocks/mode'
import { mockChangePassword, mockForgotPassword, mockSetPassword } from '@/mocks/account'
import { request } from '../client'
import { ApiError } from '../errors'
import type { components } from '../types'

// Public account endpoints (docs/frontend-contract.md). Success bodies are unknown, so nothing reads them.
// The token only travels in the request body: it is never part of a query key or an error message.
// Mutations never retry: every attempt is a user action.

export function useForgotPassword() {
  return useMutation<unknown, ApiError, { email: string }>({
    mutationFn: (input) =>
      isMock('auth') ? mockForgotPassword() : request<unknown>('/auth/forgot-password', { method: 'POST', body: input }),
  })
}

export type SetPasswordInput = { token: string; password: string }

export function useResetPassword() {
  return useMutation<unknown, ApiError, SetPasswordInput>({
    mutationFn: (input) =>
      isMock('auth') ? mockSetPassword() : request<unknown>('/auth/reset-password', { method: 'POST', body: input }),
  })
}

export function useAcceptInvite() {
  return useMutation<unknown, ApiError, SetPasswordInput>({
    mutationFn: (input) =>
      isMock('auth') ? mockSetPassword() : request<unknown>('/auth/accept-invite', { method: 'POST', body: input }),
  })
}

export type ChangePasswordInput = { current_password: string; new_password: string }
export type ChangePasswordResult = components['schemas']['AuthStatusResponse']

/**
 * POST /auth/change-password (contract/openapi.json). Signed-in users only; the body is not in the OpenAPI schema (the server reads
 * it by hand), so ChangePasswordInput is ours: { current_password, new_password }. 200 { status: "changed" }; the other sessions of the
 * user are revoked and this one stays. Errors (docs/ACCOUNT_INVITATIONS.md on the backend): 403 AUTH_CURRENT_PASSWORD_INCORRECT,
 * 422 AUTH_PASSWORD_POLICY, 403 AUTH_PASSWORD_NOT_LOCAL, 429 AUTH_ACCOUNT_LOCKED / AUTH_RATE_LIMITED (Retry-After), 401 = the session
 * itself is no longer valid (client.ts then goes to the sign-in page). A wrong current password is never a 401.
 */
export function useChangePassword() {
  return useMutation<ChangePasswordResult | void, ApiError, ChangePasswordInput>({
    mutationFn: (input) =>
      isMock('auth') ? mockChangePassword() : request<ChangePasswordResult>('/auth/change-password', { method: 'POST', body: input }),
  })
}
