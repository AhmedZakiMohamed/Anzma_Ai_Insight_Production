import type { ReactNode } from 'react'
import { useOverview } from '@/api/hooks/useDashboard'
import type { LayoutSource } from '@/api/normalize'
import { SourceBadge } from '@/components/dashboard/SourceBadge'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { isMock } from '@/mocks/mode'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatHours } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

/** Title, source label (Custom / Role default), data window and the page actions. */
export function OverviewHeader({ source, extra, actions, title }: { source?: LayoutSource; extra?: ReactNode; actions: ReactNode; /** The dashboard's own name; defaults to Overview. */ title?: string }) {
  const { filters } = useDashboardParams()
  const overview = useOverview(filters)
  return (
    <PageHeader
      title={title ?? t('page.overview.title')}
      // The badge follows whichever Overview module really serves mock data (the layout or the figures).
      mockModule={isMock('overview') ? 'overview' : 'dashboardBuilder'}
      titleAddon={<>{source && <SourceBadge source={source} />}{extra}</>}
      subtitle={tf('overview.subtitle', { window: formatHours(overview.data?.hours ?? filters.hours) })}
      asOf={overview.data?.asOf}
      actions={actions}
    />
  )
}
