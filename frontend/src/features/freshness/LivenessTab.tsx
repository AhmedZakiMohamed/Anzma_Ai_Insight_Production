import { Info } from 'lucide-react'
import { useMemo } from 'react'
import { useSourceLiveness } from '@/api/hooks/useFreshness'
import { QueryPanel } from '@/components/data/QueryPanel'
import { TablePagination } from '@/components/data/TablePagination'
import { LivenessTable } from '@/components/freshness/LivenessTable'
import { TabStatus } from '@/components/freshness/TabStatus'
import type { TabProps } from '@/components/freshness/tabTypes'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES } from './useFreshnessParams'

/**
 * Source liveness. The item shape has never been sampled (the real sample has total 0), so rows are drawn from the keys
 * present and the tab says so. Not filterable by system (the endpoint has no such parameter); building only.
 */
export function LivenessTab({ p, global }: TabProps) {
  const { building } = global.filters
  const filters = useMemo(() => ({ building, limit: p.limit, offset: p.offset }), [building, p.limit, p.offset])
  const q = useSourceLiveness(filters)
  const data = q.data
  const clearAll = () => global.update({ building: undefined })
  const countText = data ? tf(data.total === 1 ? 'liveness.count.one' : 'liveness.count.other', { n: formatNumber(data.total) }) : ''
  return (
    <>
      <div className="flex items-start gap-2 rounded-lg border border-border bg-surface-2 px-3 py-2 text-sm">
        <Info className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
        <p><strong className="font-medium">{t('liveness.unverified')}.</strong> <span className="text-muted">{t('liveness.unverified.body')}</span></p>
      </div>
      <TabStatus
        asOf={data?.asOf}
        stale={data?.snapshotStale}
        ageSeconds={data?.evaluationAgeSeconds}
        countText={countText}
        settled={!!data && !q.isFetching}
      />
      <QueryPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        total={data?.total ?? 0}
        shown={data?.items.length ?? 0}
        filtersActive={false}
        scopeActive={!!building}
        columns={4}
        copy={{
          empty: ['liveness.empty.title', 'liveness.empty.body'],
          filtered: ['liveness.empty.title', 'liveness.empty.body'],
          page: ['freshness.empty.page.title', 'freshness.empty.page.body'],
        }}
        onRetry={() => void q.refetch()}
        onClear={clearAll}
        onFirstPage={p.resetPage}
      >
        {data && (
          <>
            <LivenessTable rows={data.items} offset={data.offset} />
            <TablePagination
              offset={data.offset}
              limit={p.limit}
              shown={data.items.length}
              total={data.total}
              nextOffset={data.nextOffset}
              pageSizes={PAGE_SIZES}
              onChange={p.update}
            />
          </>
        )}
      </QueryPanel>
    </>
  )
}
