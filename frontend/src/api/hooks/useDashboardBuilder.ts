import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { isMock } from '@/mocks/mode'
import { mockLayout, mockRestoreDefaultLayout, mockSaveLayout, mockWidgetCatalog } from '@/mocks/dashboardBuilder'
import { t } from '@/lib/i18n'
import { request } from '../client'
import { dashboardErrorMessage } from '../dashboardErrors'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { RawLayoutResponse, RawWidgetCatalog } from '../models/dashboardBuilder'
import { fromLayout, normalizeCatalog, normalizeLayoutResult, type Layout } from '../normalize'

const BASE = '/api/v1/dashboard'

/** GET /widgets: only the widgets this user may use. */
export function useWidgetCatalog() {
  const mock = isMock('dashboardBuilder')
  return useQuery({
    queryKey: [...keys.dashboardBuilder.catalog, mock ? 'mock' : 'real'],
    queryFn: async () => normalizeCatalog(mock ? await mockWidgetCatalog() : await request<RawWidgetCatalog>(`${BASE}/widgets`)),
    staleTime: 5 * 60_000,
  })
}

/** GET /layout: the saved layout, or the role default. It may be shorter than what was saved (widgets the user lost access to are dropped). */
export function useLayout(enabled = true) {
  const mock = isMock('dashboardBuilder')
  return useQuery({
    queryKey: [...keys.dashboardBuilder.layout, mock ? 'mock' : 'real'],
    enabled,
    queryFn: async () => normalizeLayoutResult(mock ? await mockLayout() : await request<RawLayoutResponse>(`${BASE}/layout`)),
    staleTime: 5 * 60_000, // one fetch per view; a save or restore invalidates it. 4xx is never retried (queryClient).
  })
}

function useLayoutMutation<V>(fn: (v: V) => Promise<RawLayoutResponse>, done: string) {
  const qc = useQueryClient()
  return useMutation<unknown, ApiError, V>({
    mutationFn: fn, // the write response shape is not verified, so it is not parsed: the refetch after invalidation is the source of truth
    onSuccess: async () => {
      toast.success(done)
      await Promise.all([qc.invalidateQueries({ queryKey: keys.dashboardBuilder.layout }), qc.invalidateQueries({ queryKey: keys.dashboardBuilder.dashboards })])
    },
    onError: (e) => toast.error(dashboardErrorMessage(e)),
  })
}

/** PUT /layout (dashboard.customize). */
export function useSaveLayout() {
  return useLayoutMutation(
    (layout: Layout) => isMock('dashboardBuilder') ? mockSaveLayout(fromLayout(layout)) : request<RawLayoutResponse>(`${BASE}/layout`, { method: 'PUT', body: fromLayout(layout) }),
    t('builder.done.save'),
  )
}

/** POST /layout/restore-default (dashboard.customize): deletes the custom layout. */
export function useRestoreDefaultLayout() {
  return useLayoutMutation<void>(
    () => isMock('dashboardBuilder') ? mockRestoreDefaultLayout() : request<RawLayoutResponse>(`${BASE}/layout/restore-default`, { method: 'POST' }),
    t('builder.done.restore'),
  )
}
