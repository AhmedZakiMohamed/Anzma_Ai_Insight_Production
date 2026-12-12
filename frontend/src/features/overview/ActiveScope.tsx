import { SlidersHorizontal } from 'lucide-react'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'

/** Row under the page header naming the system and building filters in force (the period is in the subtitle). */
export function ActiveScope() {
  const { filters, clear } = useDashboardParams()
  const options = useDashboardFilters()
  const items = [
    filters.systemType && tf('overview.scope.system', { value: t(`system.${filters.systemType}`) }),
    filters.building && tf('overview.scope.building', { value: options.data?.buildings.find((b) => b.code === filters.building)?.name ?? filters.building }),
  ].filter((x): x is string => !!x)
  if (items.length === 0) return null
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ul aria-label={t('overview.scope.label')} className="flex flex-wrap items-center gap-2">
        {items.map((text) => (
          <li key={text} className="inline-flex h-6 items-center gap-1 rounded-sm border border-border-strong bg-surface-2 px-2 text-sm">
            <SlidersHorizontal className="size-3 text-muted" aria-hidden />
            {text}
          </li>
        ))}
      </ul>
      <Button variant="ghost" size="sm" onClick={clear}>{t('filter.clear')}</Button>
    </div>
  )
}
