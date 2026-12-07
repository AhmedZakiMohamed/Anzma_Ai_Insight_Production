import { useMemo } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useLiveAlerts } from '@/api/hooks/useLiveAlerts'
import { keys } from '@/api/keys'
import type { Alert, AlertFilters } from '@/api/normalize'

/** Pending live alerts that match the current filters and are not already on screen. */
export function useNewAlerts(filters: AlertFilters, shown: Alert[]) {
  const { pending, clearPending } = useLiveAlerts()
  const qc = useQueryClient()
  const { severity, status, systemType } = filters

  const count = useMemo(() => {
    const onScreen = new Set(shown.map((a) => a.id))
    return pending.filter(
      (a) =>
        !onScreen.has(a.id) &&
        (!severity || a.severity === severity) &&
        (!status || a.status === status) &&
        (!systemType || a.systemType === systemType),
    ).length
  }, [pending, shown, severity, status, systemType])

  const refresh = () => {
    clearPending()
    void qc.invalidateQueries({ queryKey: keys.alerts.lists })
    const main = document.getElementById('main')
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    main?.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' })
  }

  return { count, refresh }
}
