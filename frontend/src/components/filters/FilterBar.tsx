import { FilterX } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'

/** Layout for filter controls plus a clear action; state lives with the caller (URL). */
export function FilterBar({ children, active, count, onClear, trailing }: {
  children: ReactNode
  active: boolean
  /** Number of active filters, shown in the clear button. */
  count?: number
  onClear: () => void
  trailing?: ReactNode
}) {
  return (
    <div role="group" aria-label={t('filter.label')} className="flex flex-wrap items-center gap-2">
      {children}
      {active && (
        <Button variant="ghost" size="sm" onClick={onClear}>
          <FilterX aria-hidden />
          {count ? tf('filter.clearN', { n: count }) : t('filter.clear')}
        </Button>
      )}
      {trailing && <div className="ms-auto">{trailing}</div>}
    </div>
  )
}
