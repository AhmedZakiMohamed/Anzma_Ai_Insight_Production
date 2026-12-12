import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { IncidentStatus } from '@/api/normalize'

export const INCIDENT_STATUSES: IncidentStatus[] = ['open', 'acknowledged', 'resolved']

const pick = <T extends string>(raw: string | null, allowed: readonly T[]) => allowed.find((a) => a === raw)

export interface IncidentParams {
  status?: IncidentStatus
  q: string
}
type Patch = Partial<IncidentParams> & { incident?: number | null; compact?: boolean }

/**
 * Local incidents state in the URL: status chip, search, density and the open drawer.
 * System and building are global filters (useDashboardParams); the incidents endpoint has no hours or paging.
 */
export function useIncidentParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const id = Number(p.get('incident'))
    const filters: IncidentParams = { status: pick(p.get('status'), INCIDENT_STATUSES), q: (p.get('q') ?? '').trim() }
    return {
      filters,
      incidentId: Number.isInteger(id) && id > 0 ? id : undefined,
      compact: p.get('density') === 'compact',
    }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('status' in patch) set('status', patch.status)
        if ('q' in patch) set('q', patch.q)
        if ('incident' in patch) set('incident', patch.incident)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        return next
      }, { replace: !('incident' in patch) })
    },
    [setParams],
  )

  const clearFilters = useCallback(() => update({ status: undefined, q: '' }), [update])
  const active = !!(state.filters.status || state.filters.q)

  return { ...state, active, update, clearFilters }
}
