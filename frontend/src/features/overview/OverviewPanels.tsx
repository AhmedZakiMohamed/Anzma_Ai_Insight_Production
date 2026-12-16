import { useContext } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import type { MessageKey } from '@/lib/i18n'
import type { IncidentBar, Overview } from '@/api/normalize'
import { BarList, BarListSkeleton, type BarTone } from '@/components/data/BarList'
import { Panel } from '@/components/data/Panel'
import { EmbeddedPanelContext } from '@/components/data/panelContext'
import { SystemHealthStrip, SystemHealthStripSkeleton } from '@/components/data/SystemHealthStrip'
import { t, tf } from '@/lib/i18n'
import { KpiGrid, KpiGridSkeleton } from './KpiGrid'
import { panelState } from './panelState'
import { useClearFiltersAction } from './useClearFiltersAction'

interface Props { query: UseQueryResult<Overview>; className?: string }

const PARTS: { key: 'critical' | 'warning' | 'info' | 'resolved'; tone: BarTone }[] = [
  { key: 'critical', tone: 'critical' },
  { key: 'warning', tone: 'warning' },
  { key: 'info', tone: 'info' },
  { key: 'resolved', tone: 'ok' },
]
const total = (b: IncidentBar) => b.critical + b.warning + b.info + b.resolved

export function HealthPanel({ query }: Props) {
  const o = query.data
  const clearAction = useClearFiltersAction()
  return (
    <Panel
      title={t('overview.health.title')}
      flush
      skeleton={<SystemHealthStripSkeleton />}
      {...panelState(query)}
      empty={o && o.systems.length === 0
        ? { title: t('overview.health.empty.title'), body: t('overview.health.empty.body'), action: clearAction }
        : undefined}
    >
      {o && <SystemHealthStrip systems={o.systems} />}
    </Panel>
  )
}

export function KeyFiguresPanel({ query }: Props) {
  const o = query.data
  // Inside the "Key figures" widget the widget title already says it.
  const embedded = useContext(EmbeddedPanelContext)
  return (
    <Panel title={t('overview.keyFigures')} titleHidden={embedded} bare skeleton={<KpiGridSkeleton />} {...panelState(query)}>
      {o && <KpiGrid kpis={o.kpis} />}
    </Panel>
  )
}

export function IncidentsPanel({ query, className }: Props) {
  const o = query.data
  const clearAction = useClearFiltersAction()
  const bars = o
    ? [...o.incidentBars].sort((a, b) => b.critical - a.critical || b.warning - a.warning || total(b) - total(a))
    : []
  return (
    <Panel
      title={t('overview.incidents.title')}
      className={className}
      skeleton={<BarListSkeleton />}
      {...panelState(query)}
      empty={o && bars.length === 0
        ? { title: t('overview.incidents.empty.title'), body: t('overview.incidents.empty.body'), action: clearAction }
        : undefined}
    >
      <BarList
        label={t('overview.incidents.title')}
        rows={bars.map((b) => {
          const parts = PARTS.filter((p) => b[p.key] > 0)
          return {
            key: b.assetId,
            label: b.assetName,
            hint: b.systemType ? t(`system.${b.systemType}`) : undefined,
            segments: parts.map((p) => ({ value: b[p.key], tone: p.tone })),
            summary: parts.map((p) => tf(`incident.count.${p.key}` as MessageKey, { n: b[p.key] })).join(', '),
          }
        })}
      />
    </Panel>
  )
}
