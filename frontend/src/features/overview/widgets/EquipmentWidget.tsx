import { useMemo } from 'react'
import { useNavigate } from 'react-router'
import { useEquipmentHealth } from '@/api/hooks/useEquipment'
import { WidgetTable } from '@/components/dashboard/WidgetTable'
import { equipmentColumns } from '@/components/equipment/equipmentColumns'
import { healthStyle } from '@/components/ui/healthStyle'
import { t } from '@/lib/i18n'
import { sortItems } from '@/features/equipment/equipmentView'
import { DEFAULT_SORT } from '@/features/equipment/useEquipmentParams'
import type { WidgetProps } from '../widgets'
import { COMPACT_LIMIT } from './shared'

// Headers are plain text here: the widget has one fixed order (worst health first), the full page sorts.
const columns = equipmentColumns(DEFAULT_SORT, () => {}).map(({ sort: _sort, ...c }) => c)

export function EquipmentWidget({ filters }: WidgetProps) {
  const navigate = useNavigate()
  const q = useEquipmentHealth(filters)
  const items = q.data?.items
  const sorted = useMemo(() => sortItems(items ?? [], DEFAULT_SORT), [items])
  return (
    <WidgetTable
      label={t('equipment.table.label')}
      columns={columns}
      rows={sorted.slice(0, COMPACT_LIMIT)}
      total={sorted.length}
      rowKey={(i) => i.assetId}
      rowRail={(i) => (i.status === 'ok' ? undefined : healthStyle[i.status].rail)}
      onRowOpen={(i) => navigate(`/equipment?asset=${i.assetId}`)}
      pending={q.isPending}
      error={q.error}
      hasData={!!q.data}
      busy={q.isPlaceholderData}
      empty={{ title: t('equipment.empty.title'), body: t('equipment.empty.body') }}
      onRetry={() => void q.refetch()}
    />
  )
}
