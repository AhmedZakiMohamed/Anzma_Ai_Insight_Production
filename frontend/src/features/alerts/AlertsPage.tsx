import { useRef, useState } from 'react'
import { Play, WifiOff } from 'lucide-react'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { RunDetectionDialog } from '@/components/alerts/RunDetectionDialog'
import { useLiveAlerts } from '@/api/hooks/useLiveAlerts'
import { useAlerts } from '@/api/hooks/useAlerts'
import { isForbidden } from '@/api/errors'
import { AlertDrawer } from '@/components/alerts/AlertDrawer'
import { NewAlertsBar } from '@/components/alerts/NewAlertsBar'
import { alertColumns } from '@/components/alerts/alertColumns'
import { DataTable } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { StateMessage } from '@/components/states/StateMessage'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES, SEVERITIES, STATUSES, SYSTEMS, useAlertParams } from './useAlertParams'
import { useNewAlerts } from './useNewAlerts'

export function AlertsPage() {
  const { filters, alertId, compact, active, update, clearFilters } = useAlertParams()
  const q = useAlerts(filters)
  const page = q.data
  const live = useLiveAlerts()
  const fresh = useNewAlerts(filters, page?.items ?? [])
  const filterCount = [filters.severity, filters.status, filters.systemType].filter(Boolean).length
  const lastOpened = useRef<number | undefined>(undefined)
  const [running, setRunning] = useState(false)
  const runDenied = usePermissions().denyReason('alerts.run_detection')

  // Announce the result count only once the query has settled, not on every refetch.
  const countText = page
    ? tf(page.count === 1 ? 'alerts.count.one' : 'alerts.count.other', { n: formatNumber(page.count) })
    : ''

  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('page.alerts.title')}
        mockModule="alerts"
        actions={
          <DisabledReason reason={runDenied}>
            <Button disabled={!!runDenied} onClick={() => setRunning(true)}><Play aria-hidden />{t('alerts.run.button')}</Button>
          </DisabledReason>
        }
      />
      <RunDetectionDialog open={running} onOpenChange={setRunning} />
      <FilterBar
        active={active}
        count={filterCount}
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

      {live.state === 'unavailable' && (
        <StateMessage
          icon={WifiOff}
          role="status"
          title={t('alerts.live.unavailable.title')}
          body={t('alerts.live.unavailable.body')}
          action={<Button variant="outline" size="sm" onClick={live.retry}>{t('state.retry')}</Button>}
        />
      )}
      {live.state === 'forbidden' && <ForbiddenState message={t('alerts.live.forbidden')} />}
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      {/* lg+: overflow-clip keeps the rounded corners without a scroll container, so the header sticks to #main.
          Below lg the table scrolls sideways instead (sticky header is traded for reachable columns). */}
      <div className="overflow-clip rounded-lg border border-border bg-surface max-lg:overflow-x-auto">
        <NewAlertsBar count={fresh.count} onRefresh={() => { fresh.refresh(); update({ offset: 0 }) }} />
        {q.isPending && <TableSkeleton columns={alertColumns.length} />}
        {q.isError && !page && (
          <div className="p-6">
            {isForbidden(q.error) ? (
              <ForbiddenState bare message={q.error.message} />
            ) : (
              <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
            )}
          </div>
        )}
        {page && page.items.length === 0 && (
          <div className="p-6">
            {active ? (
              <EmptyState bare
                title={t('alerts.empty.filtered.title')}
                body={t('alerts.empty.filtered.body')}
                action={<Button variant="outline" size="sm" onClick={clearFilters}>{t('filter.clear')}</Button>}
              />
            ) : filters.offset > 0 ? (
              <EmptyState bare
                title={t('alerts.empty.page.title')}
                body={t('alerts.empty.page.body')}
                action={
                  <Button variant="outline" size="sm" onClick={() => update({ offset: 0 })}>
                    {t('alerts.empty.page.action')}
                  </Button>
                }
              />
            ) : (
              <EmptyState bare title={t('alerts.empty.title')} body={t('alerts.empty.body')} />
            )}
          </div>
        )}
        {page && page.items.length > 0 && (
          <>
            {q.isError && (
              <div className="border-b border-border p-3">
                <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />
              </div>
            )}
            <DataTable
              label={t('alerts.table.label')}
              columns={alertColumns}
              rows={page.items}
              rowKey={(a) => a.id}
              rowSeverity={(a) => a.severity}
              onRowOpen={(a) => { lastOpened.current = a.id; update({ alert: a.id }) }}
              selectedKey={alertId}
              compact={compact}
              busy={q.isPlaceholderData}
              highlightKeys={live.highlighted}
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

      <AlertDrawer id={alertId} onClose={() => update({ alert: null })} onCloseFocus={restoreFocus} />
    </div>
  )
}
