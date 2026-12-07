import { useMemo } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useLiveAlerts } from '@/api/hooks/useLiveAlerts'
import { keys } from '@/api/keys'
import type { Alert, AlertFilters } from '@/api/normalize'

/**
 * Live alerts that match the current filters but could not be merged into the visible list.
 * First pages (offset 0) merge them directly, so the count is only for later pages.
 */
export function useNewAlerts(filters: AlertFilters, shown: Alert[]) {
  const { pending, clearPending } = useLiveAlerts()
  const qc = useQueryClient()
  const { severity, status, systemType } = filters

  const count = useMemo(() => {
    if (filters.offset === 0) return 0
    const onScreen = new Set(shown.map((a) => a.id))
    return pending.filter(
      (a) =>
        !onScreen.has(a.id) &&
        (!severity || a.severity === severity) &&
        (!status || a.status === status) &&
        (!systemType || a.systemType === systemType),
    ).length
  }, [pending, shown, filters.offset, severity, status, systemType])

  /** Drops the pending list, refetches and scrolls up; the caller moves to the first page. */
  const refresh = () => {
    clearPending()
    void qc.invalidateQueries({ queryKey: keys.alerts.lists })
    const main = document.getElementById('main')
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    main?.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' })
  }

  return { count, refresh }
}
