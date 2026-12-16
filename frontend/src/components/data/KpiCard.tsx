import { Info } from 'lucide-react'
import type { Severity } from '@/api/normalize'
import { SeverityRail } from '@/components/ui/SeverityRail'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

interface Props {
  label: string
  /** Formatted value; null means the metric is not reported for the current filters. */
  value: string | null
  unit?: string
  sub?: string | null
  definition?: string
  size?: 'lead' | 'compact'
  rail?: Severity
  /** Why the value is N/A (shown when value is null). */
  naHint?: string
}

export function KpiCard({ label, value, unit, sub, definition, size = 'compact', rail, naHint }: Props) {
  return (
    <div className="relative min-w-0 overflow-hidden rounded-lg border border-border bg-surface py-3 ps-4 pe-3">
      {rail && <SeverityRail severity={rail} />}
      <dl>
        <dt className="flex items-center gap-1 text-sm text-muted">
          <span className="truncate">{label}</span>
          {definition && (
            <Tooltip>
              <TooltipTrigger asChild>
                <button type="button" aria-label={`${t('kpi.definition')}: ${label}`} className="-my-1 -ms-1 inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted hover:text-text">
                  <Info className="size-3.5" aria-hidden />
                </button>
              </TooltipTrigger>
              <TooltipContent className="max-w-xs text-xs leading-snug">{definition}</TooltipContent>
            </Tooltip>
          )}
        </dt>
        <dd className="mt-1 flex items-baseline gap-1.5">
          {value === null ? (
            <span className="text-lg text-muted" title={naHint ?? t('kpi.na.hint')}>{t('kpi.na')}</span>
          ) : (
            <>
              <span className={cn('font-semibold tabular-nums leading-none', size === 'lead' ? 'text-3xl' : 'text-xl')}>{value}</span>
              {unit && <span className="text-sm text-muted">{unit}</span>}
            </>
          )}
        </dd>
        {(sub || value === null) && <dd className="mt-1 line-clamp-2 text-xs text-muted" title={sub ?? naHint ?? t('kpi.na.hint')}>{sub ?? naHint ?? t('kpi.na.hint')}</dd>}
      </dl>
    </div>
  )
}
