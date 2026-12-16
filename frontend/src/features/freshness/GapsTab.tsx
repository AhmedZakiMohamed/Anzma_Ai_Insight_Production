import { useMemo, useRef } from 'react'
import { useDataGaps } from '@/api/hooks/useFreshness'
import { GAP_STATUSES } from '@/api/normalize'
import { DataTable } from '@/components/data/DataTable'
import { QueryPanel } from '@/components/data/QueryPanel'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { SearchInput } from '@/components/filters/SearchInput'
import { GapDrawer } from '@/components/freshness/GapDrawer'
import { gapColumns } from '@/components/freshness/gapColumns'
import { TabStatus } from '@/components/freshness/TabStatus'
import { focusRow, type TabProps } from '@/components/freshness/tabTypes'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES } from './useFreshnessParams'

export function GapsTab({ p, global }: TabProps) {
  const { systemType, building } = global.filters
  const filters = useMemo(
    () => ({ status: p.status, systemType, building, assetCode: p.q || undefined, limit: p.limit, offset: p.offset }),
    [p.status, systemType, building, p.q, p.limit, p.offset],
  )
  const q = useDataGaps(filters)
  const data = q.data
  const lastOpened = useRef<string | undefined>(undefined)
  const columns = gapColumns()
  const clearAll = () => { p.clearFilters(); global.update({ systemType: undefined, building: undefined }) }

  const countText = data ? tf(data.total === 1 ? 'gaps.count.one' : 'gaps.count.other', { n: formatNumber(data.total) }) : ''
  const openGap = p.gap ? data?.items.find((g) => g.key === p.gap) : undefined

  return (
    <>
      <FilterBar
        active={!!p.q}
        onClear={p.clearFilters}
        trailing={
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch checked={p.compact} onCheckedChange={(c) => p.update({ compact: c })} />
            {t('table.density')}
          </label>
        }
      >
        <FilterSelect
          allowAny={false}
          label={t('freshness.gapStatus.label')}
          value={p.status}
          options={GAP_STATUSES.map((s) => ({ value: s, label: t(`gaps.status.${s}`) }))}
          onChange={(status) => status && p.update({ status })}
        />
        <SearchInput
          value={p.q}
          onChange={(v) => p.update({ q: v })}
          label={t('freshness.search.label')}
          placeholder={t('freshness.search.placeholder')}
        />
      </FilterBar>

      <TabStatus asOf={data?.asOf} countText={countText} settled={!!data && !q.isFetching} />
      <QueryPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        total={data?.total ?? 0}
        shown={data?.items.length ?? 0}
        filtersActive={!!p.q}
        scopeActive={global.count > 0}
        columns={columns.length}
        copy={{
          empty: ['gaps.empty.title', 'gaps.empty.body'],
          filtered: ['gaps.empty.filtered.title', 'gaps.empty.filtered.body'],
          page: ['freshness.empty.page.title', 'freshness.empty.page.body'],
        }}
        onRetry={() => void q.refetch()}
        onClear={clearAll}
        onFirstPage={p.resetPage}
      >
        {data && (
          <>
            <DataTable
              label={t('gaps.table.label')}
              columns={columns}
              rows={data.items}
              rowKey={(g) => g.key}
              onRowOpen={(g) => { lastOpened.current = g.key; p.update({ gap: g.key }) }}
              selectedKey={p.gap}
              compact={p.compact}
              busy={q.isPlaceholderData}
            />
            <TablePagination
              offset={data.offset}
              limit={p.limit}
              shown={data.items.length}
              total={data.total}
              nextOffset={data.nextOffset}
              pageSizes={PAGE_SIZES}
              onChange={p.update}
            />
          </>
        )}
      </QueryPanel>

      <GapDrawer
        open={p.gap !== undefined}
        gap={openGap}
        loading={q.isPending}
        onClose={() => p.update({ gap: null })}
        onCloseFocus={() => focusRow(lastOpened.current)}
      />
    </>
  )
}
