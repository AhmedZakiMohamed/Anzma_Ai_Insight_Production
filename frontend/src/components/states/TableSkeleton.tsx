import { Skeleton } from '@/components/ui/skeleton'
import { t } from '@/lib/i18n'

/** Matches the DataTable layout: header row, 36px rows, rail edge. */
export function TableSkeleton({ rows = 10, columns = 7 }: { rows?: number; columns?: number }) {
  return (
    <div role="status" aria-busy="true" aria-label={t('state.loading')}>
      <div className="flex h-9 items-center gap-4 border-b border-border bg-surface-2 px-4">
        {Array.from({ length: columns }, (_, i) => (
          <Skeleton key={i} className="h-3 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} className="relative flex h-9 items-center gap-4 border-b border-border px-4">
          <span aria-hidden className="absolute inset-y-0 start-0 w-[3px] bg-border-strong" />
          {Array.from({ length: columns }, (_, i) => (
            <Skeleton key={i} className="h-3 flex-1" />
          ))}
        </div>
      ))}
    </div>
  )
}
