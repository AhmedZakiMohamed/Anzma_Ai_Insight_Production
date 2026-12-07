import { useMutation, useQueryClient } from '@tanstack/react-query'
import { request } from '../client'
import { closeAlertSocket } from '../socket'

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    onMutate: closeAlertSocket,
    mutationFn: () => request<void>('/auth/logout', { method: 'POST' }),
    onSettled: () => {
      qc.clear()
      window.location.assign('/login')
    },
  })
}
