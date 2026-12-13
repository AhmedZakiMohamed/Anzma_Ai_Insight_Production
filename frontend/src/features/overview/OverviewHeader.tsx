import type { ReactNode } from 'react'
import { useOverview } from '@/api/hooks/useDashboard'
import type { LayoutSource } from '@/api/normalize'
import { SourceBadge } from '@/components/dashboard/SourceBadge'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { USE_MOCKS } from '@/mocks'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatHours } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

/** Title, source label (Custom / Role default), data window and the page actions. */
export function OverviewHeader({ source, extra, actions }: { source?: LayoutSource; extra?: ReactNode; actions: ReactNode }) {
  const { filters } = useDashboardParams()
  const overview = useOverview(filters)
  return (
    <PageHeader
      title={t('page.overview.title')}
      mockModule={USE_MOCKS ? undefined : 'dashboardBuilder'}
      titleAddon={<>{source && <SourceBadge source={source} />}{extra}</>}
      subtitle={tf('overview.subtitle', { window: formatHours(overview.data?.hours ?? filters.hours) })}
      asOf={overview.data?.asOf}
      actions={actions}
    />
  )
}
