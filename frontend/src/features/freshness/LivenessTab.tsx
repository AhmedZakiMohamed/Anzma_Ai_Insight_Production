import { useMemo } from 'react'
import { useSourceLiveness } from '@/api/hooks/useFreshness'
import { QueryPanel } from '@/components/data/QueryPanel'
import { TabStatus } from '@/components/freshness/TabStatus'
import type { TabProps } from '@/components/freshness/tabTypes'
import { tf } from '@/lib/i18n'
import { formatNumber } from '@/lib/format'

/** Shell only: the per-item shape of /sources/liveness is unknown (docs/draft-shapes.md), so no columns are drawn. */
export function LivenessTab({ p, global }: TabProps) {
  const { systemType, building } = global.filters
  const filters = useMemo(() => ({ systemType, building, limit: p.limit, offset: 0 }), [systemType, building, p.limit])
  const q = useSourceLiveness(filters)
  const data = q.data
  const clearAll = () => global.update({ systemType: undefined, building: undefined })
  return (
    <>
      <TabStatus
        asOf={data?.asOf}
        stale={data?.snapshotStale}
        ageSeconds={data?.evaluationAgeSeconds}
        countText={data ? tf('liveness.count', { n: formatNumber(data.total) }) : ''}
        settled={!!data && !q.isFetching}
      />
      <QueryPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        total={0}
        shown={0}
        filtersActive={false}
        scopeActive={global.count > 0}
        columns={4}
        copy={{
          empty: ['liveness.empty.title', 'liveness.empty.body'],
          filtered: ['liveness.empty.title', 'liveness.empty.body'],
          page: ['liveness.empty.title', 'liveness.empty.body'],
        }}
        onRetry={() => void q.refetch()}
        onClear={clearAll}
        onFirstPage={() => undefined}
      >
        {null}
      </QueryPanel>
    </>
  )
}
