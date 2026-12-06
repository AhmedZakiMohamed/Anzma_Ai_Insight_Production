import { Skeleton } from '@/components/ui/skeleton'
import { t } from '@/lib/i18n'

export function LoadingSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div role="status" aria-busy="true" aria-label={t('state.loading')} className="space-y-3">
      <Skeleton className="h-6 w-48" />
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-9 w-full" />
      ))}
    </div>
  )
}
