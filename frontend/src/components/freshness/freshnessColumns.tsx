import { TriangleAlert } from 'lucide-react'
import type { FreshnessItem } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { FreshnessDot } from '@/components/ui/FreshnessDot'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { formatDuration } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { AssetCell, SourceCell, WhatCell } from './SeriesCells'

/** Columns of the freshness table. The asset button is the keyboard entry point; the open-gap badge jumps to the gap. */
export function freshnessColumns(onOpenGap: (i: FreshnessItem) => void): Column<FreshnessItem>[] {
  return [
    { key: 'state', header: t('freshness.col.state'), cell: (i) => <FreshnessDot state={i.state} /> },
    { key: 'asset', primary: true, header: t('freshness.col.asset'), className: 'min-w-36', cell: (i) => <AssetCell series={i} /> },
    { key: 'source', header: t('freshness.col.source'), hideBelow: 'lg', cell: (i) => <SourceCell series={i} /> },
    { key: 'what', header: t('freshness.col.what'), cell: (i) => <WhatCell series={i} /> },
    { key: 'lastObserved', header: t('freshness.col.lastObserved'), hideBelow: 'md', cell: (i) => <RelativeTime iso={i.lastObservedAt} /> },
    {
      key: 'age',
      header: t('freshness.col.age'),
      hideBelow: 'md',
      cell: (i) => tf('freshness.age', { age: formatDuration(i.ageSeconds), expected: formatDuration(i.expectedIntervalSeconds) }),
    },
    {
      key: 'gap',
      header: t('freshness.col.gap'),
      cell: (i) =>
        i.openGap ? (
          <button
            type="button"
            aria-label={tf('freshness.gap.badge.aria', { asset: i.assetCode })}
            onClick={(e) => { e.stopPropagation(); onOpenGap(i) }}
            className="inline-flex h-6 items-center gap-1 rounded-sm border border-warning bg-warning-bg px-1.5 text-xs text-warning focus-visible:outline-offset-2"
          >
            <TriangleAlert className="size-3" aria-hidden />
            {t('freshness.gap.badge')}
          </button>
        ) : (
          <span className="text-muted">{t('common.dash')}</span>
        ),
    },
  ]
}
