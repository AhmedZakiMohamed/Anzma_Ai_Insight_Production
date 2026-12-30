import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'
import { closeAlertSocket } from '../socket'
import { isMock } from '@/mocks/mode'
import { mockLogout } from '@/mocks/auth'

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    onMutate: closeAlertSocket,
    mutationFn: () => (isMock('auth') ? mockLogout() : request<void>('/auth/logout', { method: 'POST' })),
    onSettled: () => {
      qc.clear()
      window.location.assign(`${import.meta.env.BASE_URL}login`)
    },
  })
}
