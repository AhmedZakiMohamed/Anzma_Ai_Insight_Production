import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { isMock } from '@/mocks/mode'
import { t, tf } from '@/lib/i18n'
import { request } from '../client'
import { dashboardErrorMessage } from '../dashboardErrors'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { RawDashboardDelete, RawDashboardDetail, RawDashboardList } from '../models/dashboardBuilder'
import { fromLayout, normalizeDashboardList, normalizeDashboardView, type DashboardList, type DashboardView, type Layout } from '../normalize'

const BASE = '/api/v1/dashboard/dashboards'

/** GET /dashboards: the signed-in user's own dashboards, default first. Mock mode has no stored dashboards. */
export function useDashboards() {
  const mock = isMock('dashboardBuilder')
  return useQuery({
    queryKey: [...keys.dashboardBuilder.dashboards, mock ? 'mock' : 'real'],
    queryFn: async (): Promise<DashboardList> => mock ? { dashboards: [], defaultId: null, max: 20 } : normalizeDashboardList(await request<RawDashboardList>(BASE)),
    staleTime: 60_000,
  })
}

/** GET /dashboards/{id}: one dashboard with its layout (widgets the user may no longer use are already dropped). 404 for anyone else's. */
export function useDashboard(id: number | undefined) {
  return useQuery({
    queryKey: [...keys.dashboardBuilder.dashboard(id ?? 0)],
    enabled: id !== undefined,
    queryFn: async (): Promise<DashboardView> => normalizeDashboardView(await request<RawDashboardDetail>(`${BASE}/${id}`)),
    staleTime: 60_000,
  })
}

/** Any write refreshes every dashboard query and the legacy layout (the default dashboard is what /layout reads). */
function useDashboardMutation<V, R = unknown>(fn: (v: V) => Promise<R>, done?: string | ((r: R, v: V) => string)) {
  const qc = useQueryClient()
  return useMutation<R, ApiError, V>({
    mutationFn: fn,
    onSuccess: async (r, v) => {
      if (done) toast.success(typeof done === 'function' ? done(r, v) : done)
      await Promise.all([qc.invalidateQueries({ queryKey: keys.dashboardBuilder.dashboards }), qc.invalidateQueries({ queryKey: keys.dashboardBuilder.layout })])
    },
    onError: (e) => toast.error(dashboardErrorMessage(e)),
  })
}

export interface NewDashboard { name: string; description?: string; copyFrom?: number; fromRoleDefault?: boolean }

/** POST /dashboards (dashboard.customize). The first dashboard becomes the default. */
export function useCreateDashboard() {
  return useDashboardMutation<NewDashboard, DashboardView>(
    async (v) => normalizeDashboardView(await request<RawDashboardDetail>(BASE, {
      method: 'POST',
      body: { name: v.name, ...(v.description ? { description: v.description } : {}), ...(v.copyFrom ? { copy_from: v.copyFrom } : {}), ...(v.fromRoleDefault ? { from_role_default: true } : {}) },
    })),
    (r) => tf('dashboards.done.create', { name: r.info.name }),
  )
}

/** PATCH /dashboards/{id}: name and/or description. An empty description clears it. */
export function useUpdateDashboard() {
  return useDashboardMutation<{ id: number; name: string; description: string }, unknown>(
    (v) => request(`${BASE}/${v.id}`, { method: 'PATCH', body: { name: v.name, description: v.description.trim() || null } }),
    t('dashboards.done.update'),
  )
}

/** PUT /dashboards/{id}/layout. */
export function useSaveDashboardLayout(id: number | undefined) {
  return useDashboardMutation<Layout>(
    (layout) => request(`${BASE}/${id}/layout`, { method: 'PUT', body: fromLayout(layout) }),
    t('builder.done.save'),
  )
}

/** POST /dashboards/{id}/reset: this dashboard's layout returns to the role default. Other dashboards are untouched. */
export function useResetDashboard(id: number | undefined) {
  return useDashboardMutation<void>(() => request(`${BASE}/${id}/reset`, { method: 'POST' }), t('builder.done.restore'))
}

/** POST /dashboards/{id}/default. */
export function useSetDefaultDashboard() {
  return useDashboardMutation<number>((id) => request(`${BASE}/${id}/default`, { method: 'POST' }), t('dashboards.done.default'))
}

/** DELETE /dashboards/{id}. If it was the default, the server promotes another one. */
export function useDeleteDashboard() {
  return useDashboardMutation<number, RawDashboardDelete>((id) => request<RawDashboardDelete>(`${BASE}/${id}`, { method: 'DELETE' }), t('dashboards.done.delete'))
}
