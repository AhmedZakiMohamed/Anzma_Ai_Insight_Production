import type { QueryClient } from '@tanstack/react-query'
import { keys } from './keys'
import type { Alert, AlertFilters, AlertPage } from './normalize'

const matches = (f: AlertFilters, a: Alert) =>
  (!f.severity || a.severity === f.severity) &&
  (!f.status || a.status === f.status) &&
  (!f.systemType || a.systemType === f.systemType)

/**
 * Merges one live alert into every cached alerts list (design-system §8.4): dedupe by id, newest first.
 * An alert already in a list is replaced in place. New ones are only prepended to first pages
 * (offset 0) whose filters match; later pages are left alone and surface through NewAlertsBar.
 */
export function mergeAlertIntoCache(qc: QueryClient, a: Alert) {
  for (const q of qc.getQueryCache().findAll({ queryKey: keys.alerts.lists })) {
    const filters = q.queryKey[2] as AlertFilters
    qc.setQueryData<AlertPage>(q.queryKey, (page) => {
      if (!page) return page
      const at = page.items.findIndex((i) => i.id === a.id)
      if (at >= 0) {
        const items = page.items.slice()
        items[at] = a
        return { ...page, items }
      }
      if (filters.offset > 0 || !matches(filters, a)) return page
      return { ...page, count: page.count + 1, items: [a, ...page.items].slice(0, filters.limit) }
    })
  }
}
