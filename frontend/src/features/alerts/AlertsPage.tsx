import { useAlerts } from '@/api/hooks/useAlerts'
import { isForbidden } from '@/api/errors'
import { AlertDrawer } from '@/components/alerts/AlertDrawer'
import { alertColumns } from '@/components/alerts/alertColumns'
import { DataTable } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { t } from '@/lib/i18n'
import { PAGE_SIZES, SEVERITIES, STATUSES, SYSTEMS, useAlertParams } from './useAlertParams'

export function AlertsPage() {
  const { filters, alertId, compact, active, update, clearFilters } = useAlertParams()
  const q = useAlerts(filters)
  const page = q.data

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">{t('page.alerts.title')}</h1>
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
        <FilterSelect
          label={t('filter.severity')}
          value={filters.severity}
          options={SEVERITIES.map((v) => ({ value: v, label: t(`severity.${v}`) }))}
          onChange={(severity) => update({ severity })}
        />
        <FilterSelect
          label={t('filter.status')}
          value={filters.status}
          options={STATUSES.map((v) => ({ value: v, label: t(`status.${v}`) }))}
          onChange={(status) => update({ status })}
        />
        <FilterSelect
          label={t('filter.system')}
          value={filters.systemType}
          options={SYSTEMS.map((v) => ({ value: v, label: t(`system.${v}`) }))}
          onChange={(systemType) => update({ systemType })}
        />
      </FilterBar>

      <div className="overflow-hidden rounded-lg border border-border bg-surface">
        {q.isPending && <TableSkeleton columns={alertColumns.length} />}
        {q.isError && !page && (
          <div className="p-6">
            {isForbidden(q.error) ? (
              <ForbiddenState message={q.error.message} />
            ) : (
              <ErrorState error={q.error} onRetry={() => void q.refetch()} />
            )}
          </div>
        )}
        {page && page.items.length === 0 && (
          <div className="p-6">
            {active ? (
              <EmptyState
                title={t('alerts.empty.filtered.title')}
                body={t('alerts.empty.filtered.body')}
                action={<Button variant="outline" size="sm" onClick={clearFilters}>{t('filter.clear')}</Button>}
              />
            ) : filters.offset > 0 ? (
              <EmptyState
                title={t('alerts.empty.page.title')}
                body={t('alerts.empty.page.body')}
                action={
                  <Button variant="outline" size="sm" onClick={() => update({ offset: 0 })}>
                    {t('alerts.empty.page.action')}
                  </Button>
                }
              />
            ) : (
              <EmptyState title={t('alerts.empty.title')} body={t('alerts.empty.body')} />
            )}
          </div>
        )}
        {page && page.items.length > 0 && (
          <>
            {q.isError && (
              <div className="border-b border-border p-3">
                <ErrorState error={q.error} onRetry={() => void q.refetch()} />
              </div>
            )}
            <DataTable
              label={t('alerts.table.label')}
              columns={alertColumns}
              rows={page.items}
              rowKey={(a) => a.id}
              rowSeverity={(a) => a.severity}
              rowLabel={(a) => `${t('alerts.open')}: ${a.title}`}
              onRowOpen={(a) => update({ alert: a.id })}
              selectedKey={alertId}
              compact={compact}
              busy={q.isPlaceholderData}
            />
            <TablePagination
              offset={filters.offset}
              limit={filters.limit}
              shown={page.items.length}
              total={page.count}
              pageSizes={PAGE_SIZES}
              onChange={update}
            />
          </>
        )}
      </div>

      <AlertDrawer id={alertId} onClose={() => update({ alert: null })} />
    </div>
  )
}
