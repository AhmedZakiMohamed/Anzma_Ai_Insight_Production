import { useQuery } from '@tanstack/react-query'
import type { AuthMe } from '../models/auth_me'
import { normalizeMe } from '../normalize'
import { request } from '../client'
import { isUnauthorized } from '../errors'
import { keys } from '../keys'
import { USE_MOCKS } from '@/mocks'
import { mockMe } from '@/mocks/auth'

export function useMe() {
  return useQuery({
    queryKey: keys.auth.me,
    // 401 means "not signed in": resolve to null instead of an error.
    queryFn: () =>
      (USE_MOCKS ? mockMe() : request<AuthMe>('/auth/me')).then((m) => (m ? normalizeMe(m) : null)).catch((e: unknown) => {
        if (isUnauthorized(e)) return null
        throw e
      }),
    retry: false,
    staleTime: 5 * 60_000,
  })
}
