import { useMemo } from 'react'
import { useNavigate } from 'react-router'
import { useDataGaps } from '@/api/hooks/useFreshness'
import { WidgetTable } from '@/components/dashboard/WidgetTable'
import { gapColumns } from '@/components/freshness/gapColumns'
import { t } from '@/lib/i18n'
import type { WidgetProps } from '../widgets'
import { COMPACT_LIMIT } from './shared'

/** Open data gaps. System and building only. */
export function DataGapsWidget({ filters }: WidgetProps) {
  const navigate = useNavigate()
  const { systemType, building } = filters
  const query = useMemo(() => ({ status: 'open' as const, systemType, building, limit: COMPACT_LIMIT, offset: 0 }), [systemType, building])
  const q = useDataGaps(query)
  const data = q.data
  const columns = useMemo(() => gapColumns(), [])
  return (
    <WidgetTable
      label={t('gaps.table.label')}
      columns={columns}
      rows={data?.items ?? []}
      total={data?.total ?? 0}
      rowKey={(g) => g.key}
      onRowOpen={(g) => navigate(`/freshness?tab=gaps&gap=${encodeURIComponent(g.key)}`)}
      pending={q.isPending}
      error={q.error}
      hasData={!!data}
      busy={q.isPlaceholderData}
      empty={{ title: t('gaps.empty.title'), body: t('gaps.empty.body') }}
      onRetry={() => void q.refetch()}
    />
  )
}
