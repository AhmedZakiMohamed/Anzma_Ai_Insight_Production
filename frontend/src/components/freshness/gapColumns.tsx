import type { DataGap } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t } from '@/lib/i18n'
import { AssetCell, SourceCell, WhatCell, WorkHours } from './SeriesCells'
import { causeLabel, gapDurationText } from './seriesText'

export function gapColumns(): Column<DataGap>[] {
  return [
    { key: 'asset', primary: true, header: t('gaps.col.asset'), className: 'min-w-36', cell: (g) => <AssetCell series={g} /> },
    { key: 'source', header: t('gaps.col.source'), hideBelow: 'lg', cell: (g) => <SourceCell series={g} /> },
    { key: 'what', header: t('gaps.col.what'), cell: (g) => <WhatCell series={g} /> },
    { key: 'start', header: t('gaps.col.start'), cell: (g) => <RelativeTime iso={g.gapStart} /> },
    { key: 'detected', header: t('gaps.col.detected'), hideBelow: 'md', cell: (g) => <RelativeTime iso={g.detectedAt} /> },
    { key: 'duration', header: t('gaps.col.duration'), cell: gapDurationText },
    { key: 'cause', header: t('gaps.col.cause'), hideBelow: 'md', cell: (g) => causeLabel(g.cause) },
    { key: 'workHours', header: t('gaps.col.workHours'), hideBelow: 'lg', cell: (g) => <WorkHours inWorkHours={g.openedInWorkHours} /> },
  ]
}
