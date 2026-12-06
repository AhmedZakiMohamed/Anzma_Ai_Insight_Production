import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => request<void>('/auth/logout', { method: 'POST' }),
    onSettled: () => {
      qc.clear()
      window.location.assign('/login')
    },
  })
}
