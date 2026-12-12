import { useNavigate } from 'react-router'
import { useIncidents } from '@/api/hooks/useIncidents'
import { WidgetTable } from '@/components/dashboard/WidgetTable'
import { incidentColumns } from '@/components/incidents/incidentColumns'
import { t } from '@/lib/i18n'
import type { WidgetProps } from '../widgets'
import { COMPACT_LIMIT } from './shared'

/** Incidents in the order the endpoint ranks them. System and building only; the endpoint has no hours window. */
export function IncidentsWidget({ filters }: WidgetProps) {
  const navigate = useNavigate()
  const q = useIncidents({ systemType: filters.systemType, building: filters.building })
  const all = q.data ?? []
  return (
    <WidgetTable
      label={t('incidents.table.label')}
      columns={incidentColumns}
      rows={all.slice(0, COMPACT_LIMIT)}
      total={all.length}
      rowKey={(i) => i.id}
      rowSeverity={(i) => i.severity}
      onRowOpen={(i) => navigate(`/incidents?incident=${i.id}`)}
      pending={q.isPending}
      error={q.error}
      hasData={!!q.data}
      busy={q.isPlaceholderData}
      empty={{ title: t('incidents.empty.title'), body: t('incidents.empty.body') }}
      onRetry={() => void q.refetch()}
    />
  )
}
