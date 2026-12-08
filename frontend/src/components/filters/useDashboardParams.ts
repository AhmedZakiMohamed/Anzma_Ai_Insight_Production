import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { SYSTEM_TYPES, type DashboardFilters, type SystemType } from '@/api/normalize'

export const DEFAULT_HOURS = 24
export const HOURS_OPTIONS = [1, 6, 12, 24, 48, 72, 168]

function parseHours(raw: string | null) {
  const n = Number(raw)
  return raw !== null && Number.isInteger(n) && n >= 1 && n <= 168 ? n : DEFAULT_HOURS
}

/** Global dashboard filters (system, building, hours) live in the URL. */
export function useDashboardParams() {
  const [params, setParams] = useSearchParams()
  const sp = params.toString()

  const filters = useMemo<DashboardFilters>(() => {
    const p = new URLSearchParams(sp)
    return {
      hours: parseHours(p.get('hours')),
      systemType: SYSTEM_TYPES.find((s) => s === p.get('system')),
      building: p.get('building') || undefined,
    }
  }, [sp])

  const update = useCallback(
    (patch: Partial<DashboardFilters>) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        const set = (k: string, v: string | number | undefined) =>
          v === undefined || v === '' ? next.delete(k) : next.set(k, String(v))
        if ('systemType' in patch) set('system', patch.systemType)
        if ('building' in patch) set('building', patch.building)
        if ('hours' in patch) set('hours', patch.hours === DEFAULT_HOURS ? undefined : patch.hours)
        return next
      }, { replace: true })
    },
    [setParams],
  )

  const clear = useCallback(
    () => update({ systemType: undefined, building: undefined, hours: DEFAULT_HOURS }),
    [update],
  )
  const count = (filters.systemType ? 1 : 0) + (filters.building ? 1 : 0) + (filters.hours !== DEFAULT_HOURS ? 1 : 0)
  return { filters, update, clear, count }
}

export type { SystemType }
