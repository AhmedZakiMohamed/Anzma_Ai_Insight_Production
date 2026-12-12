import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { USE_MOCKS } from '@/mocks'
import { mockLayout, mockRestoreDefaultLayout, mockSaveLayout, mockWidgetCatalog } from '@/mocks/dashboardBuilder'
import { t } from '@/lib/i18n'
import { request } from '../client'
import { dashboardErrorMessage } from '../dashboardErrors'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { RawLayoutResponse, RawWidgetCatalog } from '../models/dashboardBuilder'
import { fromLayout, normalizeCatalog, normalizeLayoutResult, type Layout, type LayoutResult } from '../normalize'

const BASE = '/api/v1/dashboard'

/** GET /widgets: only the widgets this user may use. */
export function useWidgetCatalog() {
  return useQuery({
    queryKey: keys.dashboardBuilder.catalog,
    queryFn: async () => normalizeCatalog(USE_MOCKS ? await mockWidgetCatalog() : await request<RawWidgetCatalog>(`${BASE}/widgets`)),
    staleTime: 5 * 60_000,
  })
}

/** GET /layout: the saved layout, or the role default. It may be shorter than what was saved (widgets the user lost access to are dropped). */
export function useLayout() {
  return useQuery({
    queryKey: keys.dashboardBuilder.layout,
    queryFn: async () => normalizeLayoutResult(USE_MOCKS ? await mockLayout() : await request<RawLayoutResponse>(`${BASE}/layout`)),
  })
}

function useLayoutMutation<V>(fn: (v: V) => Promise<RawLayoutResponse>, done: string) {
  const qc = useQueryClient()
  return useMutation<LayoutResult, ApiError, V>({
    mutationFn: async (v) => normalizeLayoutResult(await fn(v)),
    onSuccess: async () => {
      toast.success(done)
      await qc.invalidateQueries({ queryKey: keys.dashboardBuilder.layout })
    },
    onError: (e) => toast.error(dashboardErrorMessage(e)),
  })
}

/** PUT /layout (dashboard.customize). */
export function useSaveLayout() {
  return useLayoutMutation(
    (layout: Layout) => USE_MOCKS ? mockSaveLayout(fromLayout(layout)) : request<RawLayoutResponse>(`${BASE}/layout`, { method: 'PUT', body: fromLayout(layout) }),
    t('builder.done.save'),
  )
}

/** POST /layout/restore-default (dashboard.customize): deletes the custom layout. */
export function useRestoreDefaultLayout() {
  return useLayoutMutation<void>(
    () => USE_MOCKS ? mockRestoreDefaultLayout() : request<RawLayoutResponse>(`${BASE}/layout/restore-default`, { method: 'POST' }),
    t('builder.done.restore'),
  )
}
