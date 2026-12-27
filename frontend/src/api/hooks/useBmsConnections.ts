import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { t, tDynamic } from '@/lib/i18n'
import type { BmsConnection, ConnectionInput, ProfilesResponse } from '../models/bmsConnections'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'

const BASE = '/api/v1/bms-connections'

/** Known server codes get our own copy; anything else falls back to the server's (already sanitised, fixed) message. */
export function connectionErrorMessage(e: ApiError): string {
  const known = tDynamic(`conn.error.${e.code}`, 'conn.error.unknown')
  return known !== t('conn.error.unknown') ? known : e.message || known
}

/** GET /api/v1/bms-connections/profiles (sources.view): the implemented connectors and their fields. */
export const useConnectionProfiles = () =>
  useQuery({ queryKey: keys.bmsConnections.profiles, queryFn: () => request<ProfilesResponse>(`${BASE}/profiles`), staleTime: 5 * 60_000 })

export const useConnections = () =>
  useQuery({ queryKey: keys.bmsConnections.list, queryFn: async () => (await request<{ items: BmsConnection[] }>(BASE)).items })

export const useConnection = (id: string | undefined) =>
  useQuery({ queryKey: keys.bmsConnections.detail(id ?? ''), queryFn: () => request<BmsConnection>(`${BASE}/${id}`), enabled: !!id })

function useConnectionMutation<V>(fn: (v: V) => Promise<BmsConnection | { deleted: boolean }>, done: string, quiet = false) {
  const qc = useQueryClient()
  return useMutation<BmsConnection | { deleted: boolean }, ApiError, V>({
    mutationFn: fn,
    onSuccess: async () => {
      if (done) toast.success(done)
      await qc.invalidateQueries({ queryKey: keys.bmsConnections.all })
    },
    onError: async (e) => {
      // A validation error is shown on the fields; a conflict or a block changes what the screen may offer, so refresh it.
      if (!quiet && e.status !== 422) toast.error(connectionErrorMessage(e))
      await qc.invalidateQueries({ queryKey: keys.bmsConnections.all })
    },
  })
}

export const useCreateConnection = () =>
  useConnectionMutation((v: ConnectionInput) => request<BmsConnection>(BASE, { method: 'POST', body: v }), t('conn.done.saved'))

export const useUpdateConnection = () =>
  useConnectionMutation((v: { id: string; body: ConnectionInput }) => request<BmsConnection>(`${BASE}/${v.id}`, { method: 'PUT', body: v.body }), t('conn.done.saved'))

export const useDeleteConnection = () =>
  useConnectionMutation((id: string) => request<{ deleted: boolean }>(`${BASE}/${id}`, { method: 'DELETE' }), t('conn.done.deleted'))

/** POST .../{id}/test: one bounded test run by the connector runtime (never by the browser). A failed test is a normal 200 result, not an error. */
export const useTestConnection = () =>
  useConnectionMutation((id: string) => request<BmsConnection>(`${BASE}/${id}/test`, { method: 'POST' }), '')
