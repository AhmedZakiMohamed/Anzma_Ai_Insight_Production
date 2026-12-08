import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'
import { keys } from '../keys'
import { USE_MOCKS } from '@/mocks'
import { mockLogin } from '@/mocks/auth'

export interface LoginInput {
  email: string
  password: string
}

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    // Response body is not sampled yet; the session lives in the cookie.
    mutationFn: (input: LoginInput) =>
      USE_MOCKS ? mockLogin() : request<unknown>('/auth/login', { method: 'POST', body: input }),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.auth.me }),
  })
}
