import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'
import { closeAlertSocket } from '../socket'
import { USE_MOCKS } from '@/mocks'
import { mockLogout } from '@/mocks/auth'

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    onMutate: closeAlertSocket,
    mutationFn: () => (USE_MOCKS ? mockLogout() : request<void>('/auth/logout', { method: 'POST' })),
    onSettled: () => {
      qc.clear()
      window.location.assign('/login')
    },
  })
}
