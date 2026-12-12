import { CalendarX } from 'lucide-react'
import { useMemo, useRef } from 'react'
import { useAudit } from '@/api/hooks/useAudit'
import { auditRangeInvalid } from '@/api/normalize'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { AdminPanel, type EmptyCopy } from '@/components/admin/AdminPanel'
import { AuditDrawer } from '@/components/admin/AuditDrawer'
import { auditColumns } from '@/components/admin/auditColumns'
import { auditActionLabel, KNOWN_ACTIONS, TARGET_TYPES, targetTypeLabel } from '@/components/admin/auditText'
import { DataTable } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterInput } from '@/components/filters/FilterInput'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { EmptyState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES, useAuditParams } from './useAuditParams'

const withCurrent = (values: readonly string[], current: string | undefined) => (current && !values.includes(current) ? [...values, current] : [...values])

export function AuditPage() {
  const { filters, auditId, compact, hideAccess, accessConflict, active, activeCount, update, clearFilters } = useAuditParams()
  const invalid = auditRangeInvalid(filters)
  const q = useAudit(filters)
  const data = q.data
  const lastOpened = useRef<number | undefined>(undefined)

  const actions = useMemo(() => withCurrent(KNOWN_ACTIONS, filters.action).map((a) => ({ value: a, label: auditActionLabel(a) })), [filters.action])
  const types = useMemo(() => withCurrent(TARGET_TYPES, filters.targetType).map((a) => ({ value: a, label: targetTypeLabel(a) })), [filters.targetType])

  const excluding = !!filters.excludeAction
  const showAccess = () => update({ hideAccess: false })
  const total = data?.total ?? 0
  const countText = data ? tf(total === 1 ? 'audit.count.one' : 'audit.count.other', { n: formatNumber(total) }) : ''
  const clear = <Button variant="outline" size="sm" onClick={clearFilters}>{t('filter.clear')}</Button>
  const showAccessButton = <Button variant="outline" size="sm" onClick={showAccess}>{t('audit.hidden.showAction')}</Button>
  const empty: EmptyCopy | undefined = !data ? undefined
    : total === 0
      ? active
        ? {
            title: t('audit.empty.filtered.title'), body: t(excluding ? 'audit.empty.filteredHidden.body' : 'audit.empty.filtered.body'),
            action: <div className="flex flex-wrap justify-center gap-2">{clear}{excluding && showAccessButton}</div>,
          }
        : excluding
          ? { title: t('audit.empty.hidden.title'), body: t('audit.empty.hidden.body'), action: showAccessButton }
          : { title: t('audit.empty.title'), body: t('audit.empty.body') }
      : data.items.length === 0
        ? {
            title: t('audit.empty.page.title'), body: t('audit.empty.page.body'),
            action: <Button variant="outline" size="sm" onClick={() => update({ offset: 0 })}>{t('table.firstPage')}</Button>,
          }
        : undefined

  const restoreFocus = () => {
    const el = document.querySelector<HTMLElement>(`tr[data-row-key="${lastOpened.current}"] button`)
    el?.focus()
    return !!el
  }

  return (
    <div className="space-y-4">
      <PageHeader title={t('page.audit.title')} mockModule="audit" />

      <FilterBar
        active={active}
        count={activeCount}
        onClear={clearFilters}
        trailing={
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch checked={compact} onCheckedChange={(c) => update({ compact: c })} />
            {t('table.density')}
          </label>
        }
      >
        <DisabledReason reason={accessConflict ? t('audit.filter.hideAccess.locked') : undefined}>
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch
              checked={hideAccess && !accessConflict}
              disabled={accessConflict}
              onCheckedChange={(c) => update({ hideAccess: c })}
            />
            {t('audit.filter.hideAccess')}
          </label>
        </DisabledReason>
        <FilterSelect label={t('audit.filter.action')} value={filters.action} options={actions} onChange={(action) => update({ action })} />
        <FilterSelect label={t('audit.filter.targetType')} value={filters.targetType} options={types} onChange={(targetType) => update({ targetType })} />
        <FilterInput label={t('audit.filter.targetId')} value={filters.targetId ?? ''} onCommit={(v) => update({ targetId: v || undefined })} />
        <FilterInput
          label={t('audit.filter.actor')} value={filters.actorId?.toString() ?? ''}
          onCommit={(v) => update({ actorId: Number.isInteger(Number(v)) && Number(v) > 0 ? Number(v) : undefined })}
        />
        <FilterInput
          type="date" label={t('audit.filter.from')} value={filters.after ?? ''} max={filters.before}
          invalid={invalid} describedBy={invalid ? 'audit-range-error' : undefined} onCommit={(v) => update({ after: v || undefined })}
        />
        <FilterInput
          type="date" label={t('audit.filter.to')} value={filters.before ?? ''} min={filters.after}
          invalid={invalid} describedBy={invalid ? 'audit-range-error' : undefined} onCommit={(v) => update({ before: v || undefined })}
        />
      </FilterBar>
      {invalid && <p id="audit-range-error" role="alert" className="text-sm text-critical">{t('audit.filter.rangeInvalid')}</p>}

      <p className="sr-only" aria-live="polite" role="status">{q.isFetching || invalid ? '' : countText}</p>
      {excluding && (
        <p className="flex flex-wrap items-center gap-x-1 text-sm text-muted">
          <span role="status" aria-live="polite">{t('audit.hidden.note')}</span>
          <Button variant="link" size="sm" className="h-auto p-0" onClick={showAccess}>{t('audit.hidden.show')}</Button>
        </p>
      )}
      <AdminPanel
        pending={q.isPending && !invalid}
        error={q.error}
        hasData={!!data}
        empty={empty}
        columns={auditColumns.length}
        onRetry={() => void q.refetch()}
        notice={invalid ? (
          <EmptyState bare icon={CalendarX} title={t('audit.filter.rangeInvalid')} action={<Button variant="outline" size="sm" onClick={() => update({ after: undefined, before: undefined })}>{t('filter.clear')}</Button>} />
        ) : undefined}
      >
        {data && (
          <>
            <DataTable
              label={t('audit.table.label')}
              columns={auditColumns}
              rows={data.items}
              rowKey={(e) => e.id}
              onRowOpen={(e) => { lastOpened.current = e.id; update({ audit: e.id }) }}
              selectedKey={auditId}
              compact={compact}
              busy={q.isPlaceholderData}
            />
            <TablePagination
              offset={filters.offset} limit={filters.limit} shown={data.items.length} total={total} pageSizes={PAGE_SIZES}
              onChange={(next) => update(next)}
            />
          </>
        )}
      </AdminPanel>

      <AuditDrawer
        id={auditId}
        entry={data?.items.find((e) => e.id === auditId)}
        settled={!!data && !q.isPlaceholderData}
        accessHidden={excluding}
        onShowAccess={showAccess}
        onClose={() => update({ audit: null })}
        onCloseFocus={restoreFocus}
      />
    </div>
  )
}
