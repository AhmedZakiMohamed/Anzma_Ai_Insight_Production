import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { t, tf } from '@/lib/i18n'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { DeviceHistory, DeviceList, DeviceProblem, SilentDevice } from '../models/devices'

export interface DeviceQuery {
  view: 'problems' | 'silent'
  building?: string
  system?: string
  days?: number
  limit: number
  offset: number
}

/** The list is live: it asks again every 30 seconds. */
export function useDeviceList(query: DeviceQuery) {
  return useQuery({
    queryKey: keys.devices.list(query),
    queryFn: () => request<DeviceList<DeviceProblem | SilentDevice>>('/devices/problems', { query: { ...query } }),
    refetchInterval: 30_000,
    // Keep the old page while the next one loads, but never another tab's rows: their columns differ.
    placeholderData: (previous, last) => ((last?.queryKey.at(-1) as DeviceQuery | undefined)?.view === query.view ? previous : undefined),
  })
}

export function useDeviceHistory(id: number | undefined) {
  return useQuery({
    queryKey: keys.devices.history(id ?? -1),
    queryFn: () => request<DeviceHistory>(`/devices/${id}/history`),
    enabled: id !== undefined,
    refetchInterval: 30_000,
  })
}

/** Never optimistic. Refusals are shown as sent. */
function useDeviceMutation<V, R>(fn: (v: V) => Promise<R>, done: (v: V, r: R) => string) {
  const qc = useQueryClient()
  const refresh = () => Promise.all([keys.devices.all, keys.tickets.all].map((queryKey) => qc.invalidateQueries({ queryKey })))
  return useMutation<R, ApiError, V>({
    mutationFn: fn,
    onSuccess: async (r, v) => { toast.success(done(v, r)); await refresh() },
    onError: async (e) => { toast.error(e.message); await refresh() },
  })
}

export function useDeviceReview(id: number) {
  return useDeviceMutation(
    (body: { action: 'solved' | 'removed'; reason: string }) => request(`/devices/${id}/review`, { method: 'POST', body }),
    (v) => t(v.action === 'solved' ? 'device.done.solved' : 'device.done.removed'),
  )
}

export function useDeviceTicket(id: number) {
  return useDeviceMutation(
    (body: { title: string; team_id: number; priority: string; notes: string }) =>
      request<{ id: number; number: string }>(`/devices/${id}/ticket`, { method: 'POST', body }),
    (_, r) => tf('ticket.done.create', { number: r.number }),
  )
}
