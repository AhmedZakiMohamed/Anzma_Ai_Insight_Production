import { useMutation } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockChangePassword, mockForgotPassword, mockSetPassword } from '@/mocks/account'
import { request } from '../client'
import type { ApiError } from '../errors'

// Public account endpoints (docs/frontend-contract.md). Success bodies are unknown, so nothing reads them.
// The token only travels in the request body: it is never part of a query key or an error message.

export function useForgotPassword() {
  return useMutation<unknown, ApiError, { email: string }>({
    mutationFn: (input) =>
      USE_MOCKS ? mockForgotPassword() : request<unknown>('/auth/forgot-password', { method: 'POST', body: input }),
  })
}

export type SetPasswordInput = { token: string; password: string }

export function useResetPassword() {
  return useMutation<unknown, ApiError, SetPasswordInput>({
    mutationFn: (input) =>
      USE_MOCKS ? mockSetPassword() : request<unknown>('/auth/reset-password', { method: 'POST', body: input }),
  })
}

export function useAcceptInvite() {
  return useMutation<unknown, ApiError, SetPasswordInput>({
    mutationFn: (input) =>
      USE_MOCKS ? mockSetPassword() : request<unknown>('/auth/accept-invite', { method: 'POST', body: input }),
  })
}

export type ChangePasswordInput = { current_password: string; new_password: string }

/** DRAFT endpoint (docs/draft-shapes.md). Success body unknown, so nothing reads it. */
export function useChangePassword() {
  return useMutation<unknown, ApiError, ChangePasswordInput>({
    mutationFn: (input) =>
      USE_MOCKS ? mockChangePassword() : request<unknown>('/auth/change-password', { method: 'POST', body: input }),
  })
}
