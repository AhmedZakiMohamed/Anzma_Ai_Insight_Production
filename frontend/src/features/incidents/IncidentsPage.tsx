import { useMemo, useRef } from 'react'
import { Search } from 'lucide-react'
import { useIncidents } from '@/api/hooks/useIncidents'
import { isForbidden } from '@/api/errors'
import type { Incident, IncidentStatus } from '@/api/normalize'
import { DataTable } from '@/components/data/DataTable'
import { FilterBar } from '@/components/filters/FilterBar'
import { StatusChips } from '@/components/filters/StatusChips'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { incidentColumns } from '@/components/incidents/incidentColumns'
import { IncidentDrawer } from '@/components/incidents/IncidentDrawer'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/PageHeader'
import { statusStyle } from '@/components/ui/severityStyle'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { INCIDENT_STATUSES, useIncidentParams } from './useIncidentParams'

const matchesSearch = (i: Incident, q: string) => {
  const needle = q.toLowerCase()
  return !needle || i.title.toLowerCase().includes(needle) || i.zone.toLowerCase().includes(needle)
}

export function IncidentsPage() {
  const global = useDashboardParams()
  const { filters, incidentId, compact, active, update, clearFilters } = useIncidentParams()
  // Only system and building reach the endpoint; hours does not apply to incidents.
  const q = useIncidents({ systemType: global.filters.systemType, building: global.filters.building })
  const data = q.data
  const lastOpened = useRef<number | undefined>(undefined)

  const searched = useMemo(() => (data ?? []).filter((i) => matchesSearch(i, filters.q)), [data, filters.q])
  const counts = useMemo(() => {
    const c: Record<IncidentStatus, number> = { open: 0, acknowledged: 0, resolved: 0 }
    for (const i of searched) c[i.status]++
    return c
  }, [searched])
  // API order is kept as is: the endpoint already ranks the list.
  const rows = useMemo(() => (filters.status ? searched.filter((i) => i.status === filters.status) : searched), [searched, filters.status])

  const total = data?.length ?? 0
  const countText = data
    ? rows.length === total
      ? tf(total === 1 ? 'incidents.count.one' : 'incidents.count.other', { n: formatNumber(total) })
      : tf('incidents.count.filtered', { n: formatNumber(rows.length), total: formatNumber(total) })
    : ''

  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }
  const globalClear = global.filters.systemType || global.filters.building
    ? <Button variant="outline" size="sm" onClick={() => global.update({ systemType: undefined, building: undefined })}>{t('filter.clear')}</Button>
    : undefined

  return (
    <div className="space-y-4">
      <PageHeader title={t('page.incidents.title')} mockModule="incidents" />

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
          label={t('incidents.status.label')}
          value={filters.status}
          onChange={(status) => update({ status })}
          chips={INCIDENT_STATUSES.map((s) => ({ value: s, label: t(`status.${s}`), count: counts[s], icon: statusStyle[s].icon }))}
        />
        <div className="relative">
          <Search className="pointer-events-none absolute inset-y-0 start-2.5 my-auto size-3.5 text-muted" aria-hidden />
          <Input
            type="search"
            value={filters.q}
            onChange={(e) => update({ q: e.target.value })}
            aria-label={t('incidents.search.label')}
            placeholder={t('incidents.search.placeholder')}
            className="h-8 w-64 ps-8 text-sm"
          />
        </div>
      </FilterBar>

      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <div className="overflow-clip rounded-lg border border-border bg-surface max-lg:overflow-x-auto">
        {q.isPending && <TableSkeleton columns={incidentColumns.length} />}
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
            <EmptyState bare title={t('incidents.empty.title')} body={t('incidents.empty.body')} action={globalClear} />
          </div>
        )}
        {data && total > 0 && rows.length === 0 && (
          <div className="p-6">
            <EmptyState bare
              title={t('incidents.empty.filtered.title')}
              body={t('incidents.empty.filtered.body')}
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
              label={t('incidents.table.label')}
              columns={incidentColumns}
              rows={rows}
              rowKey={(i) => i.id}
              rowSeverity={(i) => i.severity}
              onRowOpen={(i) => { lastOpened.current = i.id; update({ incident: i.id }) }}
              selectedKey={incidentId}
              compact={compact}
              busy={q.isPlaceholderData}
            />
          </>
        )}
      </div>

      <IncidentDrawer
        id={incidentId}
        preview={data?.find((i) => i.id === incidentId)}
        onClose={() => update({ incident: null })}
        onCloseFocus={restoreFocus}
      />
    </div>
  )
}
