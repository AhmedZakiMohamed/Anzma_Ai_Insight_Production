import type { EquipmentItem } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { HealthPill } from '@/components/ui/HealthPill'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import type { EquipmentParams, SortKey } from '@/features/equipment/useEquipmentParams'

export const locationText = (i: EquipmentItem) =>
  tf('equipment.location', { building: i.building, floor: i.floor, zone: i.zone })

/** Columns for the equipment table; `onSort` toggles the clicked key. */
export function equipmentColumns(sort: EquipmentParams['sort'], onSort: (key: SortKey) => void): Column<EquipmentItem>[] {
  const s = (key: SortKey) => ({ direction: sort.key === key ? sort.dir : null, onSort: () => onSort(key) })
  return [
    { key: 'status', header: t('equipment.col.status'), sort: s('status'), cell: (i) => <HealthPill status={i.status} /> },
    {
      key: 'name',
      primary: true,
      header: t('equipment.col.asset'),
      sort: s('name'),
      className: 'min-w-40',
      cell: (i) => <span className="block truncate font-medium" title={i.name}>{i.name}</span>,
    },
    { key: 'system', header: t('equipment.col.system'), sort: s('system'), hideBelow: 'lg', cell: (i) => t(`system.${i.systemType}`) },
    { key: 'location', header: t('equipment.col.location'), sort: s('location'), hideBelow: 'lg', cell: locationText },
    {
      key: 'reason',
      header: t('equipment.col.reason'),
      hideBelow: 'md',
      className: 'w-full max-w-0 min-w-48',
      cell: (i) => <span className="block truncate" title={i.reason}>{i.reason}</span>,
    },
    { key: 'activeCriticals', header: t('equipment.col.activeCriticals'), sort: s('activeCriticals'), className: 'text-end', cell: (i) => formatNumber(i.activeCriticals) },
    { key: 'events', header: t('equipment.col.events'), sort: s('events'), hideBelow: 'md', className: 'text-end', cell: (i) => formatNumber(i.events) },
    { key: 'lastSeen', header: t('equipment.col.lastSeen'), sort: s('lastSeen'), cell: (i) => <RelativeTime iso={i.lastSeen} /> },
  ]
}
