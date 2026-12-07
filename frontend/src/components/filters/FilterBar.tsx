import { FilterX } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** Layout for filter controls plus a clear action; state lives with the caller (URL). */
export function FilterBar({ children, active, onClear, trailing }: {
  children: ReactNode
  active: boolean
  onClear: () => void
  trailing?: ReactNode
}) {
  return (
    <div role="group" aria-label={t('filter.label')} className="flex flex-wrap items-center gap-2">
      {children}
      {active && (
        <Button variant="ghost" size="sm" onClick={onClear}>
          <FilterX aria-hidden />
          {t('filter.clear')}
        </Button>
      )}
      {trailing && <div className="ms-auto">{trailing}</div>}
    </div>
  )
}
