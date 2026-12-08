import { CircleCheck } from 'lucide-react'
import type { UseQueryResult } from '@tanstack/react-query'
import { SYSTEM_TYPES, type SystemType, type Trends } from '@/api/normalize'
import { BarList } from '@/components/data/BarList'
import { Panel } from '@/components/data/Panel'
import { TrendChart } from '@/components/data/TrendChart'
import { formatDecimal } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { panelState } from './panelState'

const SYSTEM_COLOR: Record<SystemType, string> = {
  HVAC: 'var(--chart-1)',
  NETWORK: 'var(--chart-2)',
  ACCESS: 'var(--chart-3)',
  CCTV: 'var(--chart-4)',
  FIRE_ALARM: 'var(--chart-5)',
}
const hasReading = (v: (number | null)[]) => v.some((x) => x !== null)

export function TrendCharts({ query }: { query: UseQueryResult<Trends> }) {
  const d = query.data
  const state = panelState(query)
  const asOf = d?.asOf

  const active = d ? SYSTEM_TYPES.filter((s) => d.eventsBySystem[s].some((n) => n > 0)) : []
  const quiet = d ? SYSTEM_TYPES.filter((s) => !active.includes(s) && d.eventsBySystem[s].length > 0).map((s) => t(`system.${s}`)) : []
  const latest = (v: (number | null)[]) => [...v].reverse().find((x) => x !== null)

  return (
    <div className="space-y-4">
      <Panel
        title={t('overview.charts.events')}
        asOf={asOf}
        {...state}
        empty={d && active.length === 0 ? { title: t('overview.charts.empty.title'), body: t('overview.charts.empty.events') } : undefined}
      >
        {d && (
          <>
            <TrendChart
              buckets={d.buckets}
              labelAt="peak"
              maxFractionDigits={0}
              summary={`${t('overview.charts.events')}: ${active.map((s) => t(`system.${s}`)).join(', ')}`}
              series={active.map((s) => ({ key: s, label: t(`system.${s}`), values: d.eventsBySystem[s], color: SYSTEM_COLOR[s] }))}
            />
            {quiet.length > 0 && <p className="mt-1 text-xs text-muted">{tf('overview.charts.eventsQuiet', { systems: quiet.join(', ') })}</p>}
          </>
        )}
      </Panel>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Panel
          title={t('overview.charts.temp')}
          asOf={asOf}
          {...state}
          empty={d && !hasReading(d.hvacAvgTemp) ? { title: t('overview.charts.empty.title'), body: t('overview.charts.empty.temp') } : undefined}
        >
          {d && (
            <TrendChart
              buckets={d.buckets}
              unit="°C"
              summary={`${t('overview.charts.temp')}, latest ${formatDecimal(latest(d.hvacAvgTemp) ?? 0, 1)} °C`}
              series={[{ key: 'temp', label: t('overview.series.temp'), values: d.hvacAvgTemp, color: 'var(--chart-1)' }]}
            />
          )}
        </Panel>

        <Panel
          title={t('overview.charts.bandwidth')}
          asOf={asOf}
          {...state}
          empty={d && !hasReading(d.bandwidthPeak) ? { title: t('overview.charts.empty.title'), body: t('overview.charts.empty.bandwidth') } : undefined}
        >
          {d && (
            <TrendChart
              buckets={d.buckets}
              unit={d.bandwidthUnit}
              summary={`${t('overview.charts.bandwidth')}, average and peak`}
              series={[
                { key: 'peak', label: t('overview.series.peak'), values: d.bandwidthPeak, color: 'var(--chart-2)' },
                { key: 'avg', label: t('overview.series.avg'), values: d.bandwidthAvg, color: 'var(--chart-3)' },
              ]}
            />
          )}
        </Panel>

        <Panel
          title={t('overview.charts.access')}
          asOf={asOf}
          {...state}
          empty={d && d.accessDenied.every((n) => n === 0)
            ? { title: t('overview.charts.access.none.title'), body: t('overview.charts.access.none.body'), icon: CircleCheck }
            : undefined}
        >
          {d && (
            <TrendChart
              buckets={d.buckets}
              maxFractionDigits={0}
              summary={t('overview.charts.access')}
              series={[{ key: 'denied', label: t('overview.series.denied'), values: d.accessDenied, color: 'var(--chart-3)' }]}
            />
          )}
        </Panel>
      </div>
    </div>
  )
}

export function TopAssetsPanel({ query }: { query: UseQueryResult<Trends> }) {
  const d = query.data
  return (
    <Panel
      title={t('overview.topAssets.title')}
      asOf={d?.asOf}
      {...panelState(query)}
      empty={d && d.topAssets.length === 0 ? { title: t('overview.topAssets.empty.title'), body: t('overview.topAssets.empty.body') } : undefined}
    >
      {d && (
        <BarList
          label={t('overview.topAssets.title')}
          rows={d.topAssets.map((a) => ({
            key: a.label,
            label: a.label,
            segments: [{ value: a.value, tone: 'primary' }],
            summary: tf(a.value === 1 ? 'overview.events.one' : 'overview.events.other', { n: a.value }),
          }))}
        />
      )}
    </Panel>
  )
}
