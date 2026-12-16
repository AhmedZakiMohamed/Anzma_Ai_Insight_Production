import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'
import { keys } from '../keys'
import { isMock } from '@/mocks/mode'
import { mockLogin } from '@/mocks/auth'

export interface LoginInput {
  email: string
  password: string
}

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    // The body is not read: the session lives in the HttpOnly cookie. No retry: a failed login is never repeated automatically.
    mutationFn: (input: LoginInput) =>
      isMock('auth') ? mockLogin() : request<unknown>('/auth/login', { method: 'POST', body: input }),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.auth.me }),
  })
}
