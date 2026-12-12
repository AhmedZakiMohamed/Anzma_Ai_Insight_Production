import type { useDashboardParams } from '@/components/filters/useDashboardParams'
import type { useFreshnessParams } from '@/features/freshness/useFreshnessParams'

/** What every tab receives from the page: the local URL state and the global (system, building) filters. */
export interface TabProps {
  p: ReturnType<typeof useFreshnessParams>
  global: ReturnType<typeof useDashboardParams>
}

/** Restores focus to the row button that opened a drawer. Returns true when it moved focus. */
export function focusRow(key: string | undefined) {
  if (key === undefined) return false
  const el = document.querySelector<HTMLElement>(`tr[data-row-key="${CSS.escape(key)}"] button`)
  el?.focus()
  return !!el
}
