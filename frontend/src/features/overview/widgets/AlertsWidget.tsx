import { useNavigate } from 'react-router'
import { useAlerts } from '@/api/hooks/useAlerts'
import { alertColumns } from '@/components/alerts/alertColumns'
import { WidgetTable } from '@/components/dashboard/WidgetTable'
import { t } from '@/lib/i18n'
import type { WidgetProps } from '../widgets'
import { COMPACT_LIMIT } from './shared'

/** Latest alerts. The alerts endpoint takes system only (no building or hours). */
export function AlertsWidget({ filters }: WidgetProps) {
  const navigate = useNavigate()
  const q = useAlerts({ systemType: filters.systemType, limit: COMPACT_LIMIT, offset: 0 })
  const page = q.data
  return (
    <WidgetTable
      label={t('alerts.table.label')}
      columns={alertColumns}
      rows={page?.items ?? []}
      total={page?.count ?? 0}
      rowKey={(a) => a.id}
      rowSeverity={(a) => a.severity}
      onRowOpen={(a) => navigate(`/alerts?alert=${a.id}`)}
      pending={q.isPending}
      error={q.error}
      hasData={!!page}
      busy={q.isPlaceholderData}
      empty={{ title: t('alerts.empty.title'), body: t('alerts.empty.body') }}
      onRetry={() => void q.refetch()}
    />
  )
}
