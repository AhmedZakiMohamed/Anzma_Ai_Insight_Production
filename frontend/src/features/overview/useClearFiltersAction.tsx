import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** "Clear filters" button for empty states, or undefined when no global filter is active. */
export function useClearFiltersAction() {
  const { clear, count } = useDashboardParams()
  return count > 0 ? <Button variant="outline" size="sm" onClick={clear}>{t('filter.clear')}</Button> : undefined
}
