import { useMemo } from 'react'
import { useNavigate } from 'react-router'
import { useFreshness } from '@/api/hooks/useFreshness'
import type { FreshnessItem } from '@/api/normalize'
import { WidgetTable } from '@/components/dashboard/WidgetTable'
import { freshnessColumns } from '@/components/freshness/freshnessColumns'
import { freshnessStyle } from '@/components/ui/freshnessStyle'
import { t } from '@/lib/i18n'
import type { WidgetProps } from '../widgets'
import { COMPACT_LIMIT } from './shared'

/** Freshness by asset. System and building only: the endpoint has no hours window. */
export function FreshnessWidget({ filters }: WidgetProps) {
  const navigate = useNavigate()
  const { systemType, building } = filters
  const query = useMemo(() => ({ systemType, building, limit: COMPACT_LIMIT, offset: 0 }), [systemType, building])
  const q = useFreshness(query)
  const data = q.data
  const columns = useMemo(
    () => freshnessColumns((i: FreshnessItem) => { if (i.openGap) navigate(`/freshness?tab=gaps&gap=${encodeURIComponent(i.openGap.key)}`) }),
    [navigate],
  )
  return (
    <WidgetTable
      label={t('freshness.table.label')}
      columns={columns}
      rows={data?.items ?? []}
      total={data?.total ?? 0}
      rowKey={(i) => i.key}
      rowRail={(i) => (i.state === 'fresh' ? undefined : freshnessStyle[i.state].rail)}
      onRowOpen={(i) => navigate(`/freshness?asset=${encodeURIComponent(i.key)}`)}
      pending={q.isPending}
      error={q.error}
      hasData={!!data}
      busy={q.isPlaceholderData}
      empty={{ title: t('freshness.empty.title'), body: t('freshness.empty.body') }}
      onRetry={() => void q.refetch()}
    />
  )
}
