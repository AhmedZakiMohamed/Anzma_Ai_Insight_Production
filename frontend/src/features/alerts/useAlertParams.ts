import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { AlertFilters, IncidentStatus, Severity, SystemType } from '@/api/normalize'

export const SEVERITIES: Severity[] = ['critical', 'warning', 'info']
export const STATUSES: IncidentStatus[] = ['open', 'acknowledged', 'resolved']
// The alerts endpoint takes UI system codes (NETWORK, ACCESS); dashboard/filters DB codes go through systemFromDb.
export const SYSTEMS: SystemType[] = ['HVAC', 'NETWORK', 'ACCESS', 'CCTV', 'FIRE_ALARM']
export const PAGE_SIZES = [25, 50, 100] as const
const DEFAULT_LIMIT = 50

const pick = <T extends string>(raw: string | null, allowed: readonly T[]) =>
  allowed.find((a) => a === raw)
const posInt = (raw: string | null) => {
  const n = Number(raw)
  return raw !== null && Number.isInteger(n) && n > 0 ? n : undefined
}

type Patch = Partial<AlertFilters> & { alert?: number | null; compact?: boolean }

/** All alerts-screen state lives in the URL: filters, paging, density and the open drawer. */
export function useAlertParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const state = useMemo(() => {
    const p = new URLSearchParams(sp)
    const requested = posInt(p.get('limit'))
    const filters: AlertFilters = {
      severity: pick(p.get('severity'), SEVERITIES),
      status: pick(p.get('status'), STATUSES),
      systemType: pick(p.get('system'), SYSTEMS),
      limit: PAGE_SIZES.find((n) => n === requested) ?? DEFAULT_LIMIT,
      offset: Number(p.get('offset')) > 0 ? Math.floor(Number(p.get('offset'))) : 0,
    }
    return { filters, alertId: posInt(p.get('alert')), compact: p.get('density') === 'compact' }
  }, [sp])

  const update = useCallback(
    (patch: Patch) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined | null) =>
          v === undefined || v === null || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('severity' in patch) set('severity', patch.severity)
        if ('status' in patch) set('status', patch.status)
        if ('systemType' in patch) set('system', patch.systemType)
        if ('limit' in patch) set('limit', patch.limit === DEFAULT_LIMIT ? undefined : patch.limit)
        if ('offset' in patch) set('offset', patch.offset || undefined)
        if ('alert' in patch) set('alert', patch.alert)
        if ('compact' in patch) set('density', patch.compact ? 'compact' : undefined)
        // Any filter or page-size change goes back to the first page unless offset is given.
        if (!('offset' in patch) && ('severity' in patch || 'status' in patch || 'systemType' in patch || 'limit' in patch))
          next.delete('offset')
        return next
      }, { replace: !('alert' in patch) })
    },
    [setParams],
  )

  const clearFilters = useCallback(
    () => update({ severity: undefined, status: undefined, systemType: undefined }),
    [update],
  )
  const active = !!(state.filters.severity || state.filters.status || state.filters.systemType)

  return { ...state, active, update, clearFilters }
}
