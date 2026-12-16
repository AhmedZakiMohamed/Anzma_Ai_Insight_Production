import { useMemo, useRef } from 'react'
import { Search } from 'lucide-react'
import { useEquipmentHealth } from '@/api/hooks/useEquipment'
import { isForbidden } from '@/api/errors'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { DataTable } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { equipmentColumns } from '@/components/equipment/equipmentColumns'
import { EquipmentDrawer } from '@/components/equipment/EquipmentDrawer'
import { FilterBar } from '@/components/filters/FilterBar'
import { StatusChips } from '@/components/filters/StatusChips'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { healthStyle } from '@/components/ui/healthStyle'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/PageHeader'
import { Switch } from '@/components/ui/switch'
import { formatHours, formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { countByStatus, FIRST_DIR, matchesSearch, sortItems } from './equipmentView'
import { HEALTH_STATUSES, PAGE_SIZES, useEquipmentParams, type SortKey } from './useEquipmentParams'

export function EquipmentPage() {
  const global = useDashboardParams()
  const { filters, assetId, compact, active, update, clearFilters } = useEquipmentParams()
  const q = useEquipmentHealth(global.filters)
  const data = q.data
  const items = data?.items
  const lastOpened = useRef<number | undefined>(undefined)

  const searched = useMemo(() => (items ?? []).filter((i) => matchesSearch(i, filters.q)), [items, filters.q])
  const counts = useMemo(() => countByStatus(searched), [searched])
  const rows = useMemo(
    () => sortItems(filters.status ? searched.filter((i) => i.status === filters.status) : searched, filters.sort),
    [searched, filters.status, filters.sort],
  )
  // Global filters can shrink the list under a stored offset: show the last page instead of an empty one.
  const offset = Math.min(filters.offset, Math.max(0, Math.floor((rows.length - 1) / filters.limit) * filters.limit))
  const pageRows = rows.slice(offset, offset + filters.limit)

  const onSort = (key: SortKey) =>
    update({
      sort: { key, dir: filters.sort.key === key ? (filters.sort.dir === 'asc' ? 'desc' : 'asc') : FIRST_DIR[key] },
    })
  const columns = equipmentColumns(filters.sort, onSort)

  const total = items?.length ?? 0
  const countText = data
    ? rows.length === total
      ? tf(total === 1 ? 'equipment.count.one' : 'equipment.count.other', { n: formatNumber(total) })
      : tf('equipment.count.filtered', { n: formatNumber(rows.length), total: formatNumber(total) })
    : ''

  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }
  const openItem = assetId !== undefined ? items?.find((i) => i.assetId === assetId) : undefined
  const globalClear = global.count > 0
    ? <Button variant="outline" size="sm" onClick={global.clear}>{t('filter.clear')}</Button>
    : undefined

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('page.equipment.title')}
        subtitle={data ? tf('equipment.subtitle', { window: formatHours(global.filters.hours), count: countText }) : formatHours(global.filters.hours)}
        subtitleHidden
        asOf={data?.asOf}
        mockModule="equipment"
      />

      <FilterBar
        active={active}
        onClear={clearFilters}
        trailing={
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch checked={compact} onCheckedChange={(c) => update({ compact: c })} />
            {t('table.density')}
          </label>
        }
      >
        <StatusChips
          label={t('equipment.status.label')}
          value={filters.status}
          onChange={(status) => update({ status })}
          chips={HEALTH_STATUSES.map((s) => ({ value: s, label: t(`health.${s}`), count: counts[s], icon: healthStyle[s].icon }))}
        />
        <div className="relative">
          <Search className="pointer-events-none absolute inset-y-0 start-2.5 my-auto size-3.5 text-muted" aria-hidden />
          <Input
            type="search"
            value={filters.q}
            onChange={(e) => update({ q: e.target.value })}
            aria-label={t('equipment.search.label')}
            placeholder={t('equipment.search.placeholder')}
            className="h-8 w-64 ps-8 text-sm"
          />
        </div>
      </FilterBar>

      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <div className="overflow-clip rounded-lg border border-border bg-surface max-lg:overflow-x-auto">
        {q.isPending && <TableSkeleton columns={columns.length} />}
        {q.isError && !data && (
          <div className="p-6">
            {isForbidden(q.error) ? (
              <ForbiddenState bare message={q.error.message} />
            ) : (
              <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
            )}
          </div>
        )}
        {data && total === 0 && (
          <div className="p-6">
            <EmptyState bare title={t('equipment.empty.title')} body={t('equipment.empty.body')} action={globalClear} />
          </div>
        )}
        {data && total > 0 && rows.length === 0 && (
          <div className="p-6">
            <EmptyState bare
              title={t('equipment.empty.filtered.title')}
              body={t('equipment.empty.filtered.body')}
              action={<Button variant="outline" size="sm" onClick={clearFilters}>{t('filter.clear')}</Button>}
            />
          </div>
        )}
        {data && rows.length > 0 && (
          <>
            {q.isError && (
              <div className="border-b border-border p-3">
                <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
              </div>
            )}
            <DataTable
              label={t('equipment.table.label')}
              columns={columns}
              rows={pageRows}
              rowKey={(i) => i.assetId}
              rowRail={(i) => (i.status === 'ok' ? undefined : healthStyle[i.status].rail)}
              onRowOpen={(i) => { lastOpened.current = i.assetId; update({ asset: i.assetId }) }}
              selectedKey={assetId}
              compact={compact}
              busy={q.isPlaceholderData}
            />
            <TablePagination
              offset={offset}
              limit={filters.limit}
              shown={pageRows.length}
              total={rows.length}
              pageSizes={PAGE_SIZES}
              onChange={update}
            />
          </>
        )}
      </div>

      <EquipmentDrawer
        id={assetId}
        item={openItem}
        loading={q.isPending}
        onClose={() => update({ asset: null })}
        onCloseFocus={restoreFocus}
      />
    </div>
  )
}
