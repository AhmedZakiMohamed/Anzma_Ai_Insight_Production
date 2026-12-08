import type { MessageKey } from '@/lib/i18n'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { useOverview, useTrends } from '@/api/hooks/useDashboard'
import type { IncidentBar } from '@/api/normalize'
import { BarList, type BarTone } from '@/components/data/BarList'
import { Panel } from '@/components/data/Panel'
import { SystemHealthStrip } from '@/components/data/SystemHealthStrip'
import { Button } from '@/components/ui/button'
import { AsOfStamp } from '@/components/ui/AsOfStamp'
import { formatHours } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { KpiGrid } from './KpiGrid'
import { panelState } from './panelState'
import { TopAssetsPanel, TrendCharts } from './TrendsSection'

const PARTS: { key: 'critical' | 'warning' | 'info' | 'resolved'; tone: BarTone }[] = [
  { key: 'critical', tone: 'critical' },
  { key: 'warning', tone: 'warning' },
  { key: 'info', tone: 'info' },
  { key: 'resolved', tone: 'ok' },
]
const total = (b: IncidentBar) => b.critical + b.warning + b.info + b.resolved

export function OverviewPage() {
  const { filters, clear, count } = useDashboardParams()
  const overview = useOverview(filters)
  const trends = useTrends(filters)
  const o = overview.data
  const state = panelState(overview)

  const bars = o
    ? [...o.incidentBars].sort((a, b) => b.critical - a.critical || b.warning - a.warning || total(b) - total(a))
    : []
  const clearAction = count > 0 ? <Button variant="outline" size="sm" onClick={clear}>{t('filter.clear')}</Button> : undefined

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold">{t('page.overview.title')}</h1>
          <p className="text-sm text-muted">
            {tf('overview.subtitle', { window: formatHours(o?.hours ?? filters.hours) })}
          </p>
        </div>
        {o && <AsOfStamp iso={o.asOf} />}
      </div>

      <Panel
        title={t('overview.health.title')}
        asOf={o?.asOf}
        flush
        skeletonHeight="h-32"
        {...state}
        empty={o && o.systems.length === 0
          ? { title: t('overview.health.empty.title'), body: t('overview.health.empty.body') }
          : undefined}
      >
        {o && <SystemHealthStrip systems={o.systems} />}
      </Panel>
      {o && o.systems.length === 0 && clearAction}

      <Panel title={t('overview.keyFigures')} asOf={o?.asOf} bare skeletonHeight="h-40" {...state}>
        {o && <KpiGrid kpis={o.kpis} />}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel
          title={t('overview.incidents.title')}
          asOf={o?.asOf}
          className="xl:col-span-2"
          {...state}
          empty={o && bars.length === 0
            ? { title: t('overview.incidents.empty.title'), body: t('overview.incidents.empty.body') }
            : undefined}
        >
          <BarList
            label={t('overview.incidents.title')}
            rows={bars.map((b) => {
              const parts = PARTS.filter((p) => b[p.key] > 0)
              return {
                key: b.assetId,
                label: b.assetName,
                hint: t(`system.${b.systemType}`),
                segments: parts.map((p) => ({ value: b[p.key], tone: p.tone })),
                summary: parts.map((p) => tf(`incident.count.${p.key}` as MessageKey, { n: b[p.key] })).join(', '),
              }
            })}
          />
        </Panel>
        <TopAssetsPanel query={trends} />
      </div>

      <TrendCharts query={trends} />
    </div>
  )
}
