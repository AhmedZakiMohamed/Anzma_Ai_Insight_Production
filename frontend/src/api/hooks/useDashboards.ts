import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { isMock } from '@/mocks/mode'
import { t, tf } from '@/lib/i18n'
import { request } from '../client'
import { dashboardErrorMessage } from '../dashboardErrors'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { RawDashboardDelete, RawDashboardDetail, RawDashboardGrants, RawDashboardList, RawShareTargets } from '../models/dashboardBuilder'
import {
  fromLayout, normalizeDashboardList, normalizeDashboardView, normalizeGrants, normalizeShareTargets,
  type DashboardGrants, type DashboardList, type DashboardView, type Layout, type ShareTargets,
} from '../normalize'

const BASE = '/api/v1/dashboard/dashboards'

/** GET /dashboards: the dashboards the signed-in user owns and the ones shared with them, their own default first. Mock mode has no stored dashboards. */
export function useDashboards() {
  const mock = isMock('dashboardBuilder')
  return useQuery({
    queryKey: [...keys.dashboardBuilder.dashboards, mock ? 'mock' : 'real'],
    queryFn: async (): Promise<DashboardList> => mock ? { dashboards: [], defaultId: null, max: 20 } : normalizeDashboardList(await request<RawDashboardList>(BASE)),
    staleTime: 60_000,
  })
}

/** GET /dashboards/{id}: one dashboard with its layout (widgets the user may no longer use are already dropped). 404 when it is neither yours nor shared with you. */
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

/** PUT /dashboards/{id}/layout. ``version`` (from GET) goes in If-Match, so a save over someone else's newer save is refused with 409. */
export function useSaveDashboardLayout(id: number | undefined, version?: number) {
  return useDashboardMutation<Layout>(
    (layout) => request(`${BASE}/${id}/layout`, { method: 'PUT', body: fromLayout(layout), ...(version !== undefined ? { headers: { 'If-Match': String(version) } } : {}) }),
    t('builder.done.save'),
  )
}

/**
 * Keeps an unsaved draft after a conflict: creates a new dashboard of your own and saves the draft into it. The name is
 * "<name> (my copy)", then "(2)", "(3)" ... when taken.
 */
export function useSaveDraftAsCopy() {
  return useDashboardMutation<{ name: string; layout: Layout }, DashboardView>(
    async ({ name, layout }) => {
      for (let n = 1; ; n++) {
        const label = tf('share.copy.name', { name }).slice(0, 80 - (n > 1 ? ` (${n})`.length : 0)).trim() + (n > 1 ? ` (${n})` : '')
        try {
          const made = normalizeDashboardView(await request<RawDashboardDetail>(BASE, { method: 'POST', body: { name: label } }))
          return normalizeDashboardView(await request<RawDashboardDetail>(`${BASE}/${made.info.id}/layout`, { method: 'PUT', body: fromLayout(layout) }))
        } catch (e) {
          if (!(e instanceof Error && 'status' in e && (e as ApiError).status === 409 && n < 6) || /at most/i.test(e.message)) throw e   // 409 for a taken name: try the next; the dashboard limit is final
        }
      }
    },
    (r) => tf('share.copy.done', { name: r.info.name }),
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

/** GET /dashboards/{id}/grants (owner): who it is shared with. */
export function useDashboardGrants(id: number | undefined) {
  return useQuery({
    queryKey: [...keys.dashboardBuilder.grants(id ?? 0)],
    enabled: id !== undefined,
    queryFn: async (): Promise<DashboardGrants> => normalizeGrants(await request<RawDashboardGrants>(`${BASE}/${id}/grants`)),
  })
}

export interface GrantInput { type: 'user' | 'role'; targetId: number; access: 'view' | 'edit' }

/** PUT /dashboards/{id}/grants: the complete list of recipients; anyone left out loses access. */
export function useSaveGrants(id: number | undefined) {
  const qc = useQueryClient()
  return useMutation<DashboardGrants, ApiError, GrantInput[]>({
    mutationFn: async (grants) => normalizeGrants(await request<RawDashboardGrants>(`${BASE}/${id}/grants`, {
      method: 'PUT', body: { grants: grants.map((g) => ({ grantee_type: g.type, grantee_id: g.targetId, access: g.access })) },
    })),
    onSuccess: async () => {
      toast.success(t('share.done'))
      await Promise.all([qc.invalidateQueries({ queryKey: keys.dashboardBuilder.dashboards }), qc.invalidateQueries({ queryKey: keys.dashboardBuilder.layout })])
    },
    onError: (e) => toast.error(dashboardErrorMessage(e)),
  })
}

/** GET /dashboards/share-targets?q=: active people (name and work email) and roles matching a search of at least 2 characters; nothing is listed without one (needs dashboard.share). */
export const SHARE_QUERY_MIN = 2
export function useShareTargets(q: string, enabled: boolean) {
  return useQuery({
    queryKey: [...keys.dashboardBuilder.shareTargets(q)],
    enabled: enabled && q.trim().length >= SHARE_QUERY_MIN,
    queryFn: async (): Promise<ShareTargets> => normalizeShareTargets(await request<RawShareTargets>(`${BASE}/share-targets`, { query: q ? { q } : undefined })),
    staleTime: 30_000,
  })
}
