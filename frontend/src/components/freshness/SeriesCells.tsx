import { Moon, Sun } from 'lucide-react'
import { seriesWhat, type SeriesRef } from '@/api/normalize'
import { t } from '@/lib/i18n'

export const Dash = () => <span className="text-muted">{t('common.dash')}</span>

/** Metric or event type, with its record kind as a text label. */
export function WhatCell({ series }: { series: SeriesRef }) {
  return (
    <span className="inline-flex items-baseline gap-1.5">
      <span>{seriesWhat(series)}</span>
      <span className="text-xs text-muted">{t(`freshness.kind.${series.recordKind}`)}</span>
    </span>
  )
}

export const SourceCell = ({ series }: { series: SeriesRef }) => (series.sourceCode ? <span>{series.sourceCode}</span> : <Dash />)

export const AssetCell = ({ series }: { series: SeriesRef }) => (
  <span className="block truncate font-medium" title={series.assetCode} dir="ltr">{series.assetCode}</span>
)

/** Work-hours flag: icon plus text, never color alone. */
export function WorkHours({ inWorkHours }: { inWorkHours: boolean }) {
  const Icon = inWorkHours ? Sun : Moon
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <Icon className="size-3.5 text-muted" aria-hidden />
      {t(inWorkHours ? 'gaps.workHours.in' : 'gaps.workHours.out')}
    </span>
  )
}
