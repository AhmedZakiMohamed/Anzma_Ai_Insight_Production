import { Skeleton } from '@/components/ui/skeleton'
import { t } from '@/lib/i18n'

export function DashboardGridSkeleton() {
  return (
    <div role="status" aria-busy="true" aria-label={t('overview.loading')} className="grid gap-4 md:grid-cols-2">
      {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-72 w-full" />)}
    </div>
  )
}
