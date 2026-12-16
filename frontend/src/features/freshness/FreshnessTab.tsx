import { useMemo, useRef } from 'react'
import { useFreshness } from '@/api/hooks/useFreshness'
import { FRESHNESS_STATES, type FreshnessItem } from '@/api/normalize'
import { DataTable } from '@/components/data/DataTable'
import { QueryPanel } from '@/components/data/QueryPanel'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { SearchInput } from '@/components/filters/SearchInput'
import { StatusChips } from '@/components/filters/StatusChips'
import { FreshnessDrawer } from '@/components/freshness/FreshnessDrawer'
import { freshnessColumns } from '@/components/freshness/freshnessColumns'
import { TabStatus } from '@/components/freshness/TabStatus'
import { focusRow, type TabProps } from '@/components/freshness/tabTypes'
import { freshnessStyle } from '@/components/ui/freshnessStyle'
import { Switch } from '@/components/ui/switch'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PAGE_SIZES } from './useFreshnessParams'

export function FreshnessTab({ p, global }: TabProps) {
  const { systemType, building } = global.filters
  const filters = useMemo(
    () => ({ systemType, building, state: p.state, assetCode: p.q || undefined, limit: p.limit, offset: p.offset }),
    [systemType, building, p.state, p.q, p.limit, p.offset],
  )
  const q = useFreshness(filters)
  const data = q.data
  const lastOpened = useRef<string | undefined>(undefined)

  const onViewGap = (i: FreshnessItem) => {
    if (i.openGap) p.update({ tab: 'gaps', gap: i.openGap.key, q: i.assetCode })
  }
  const columns = freshnessColumns(onViewGap)
  const clearAll = () => { p.clearFilters(); global.update({ systemType: undefined, building: undefined }) }

  const countText = data ? tf(data.total === 1 ? 'freshness.count.one' : 'freshness.count.other', { n: formatNumber(data.total) }) : ''
  const openItem = p.asset ? data?.items.find((i) => i.key === p.asset) : undefined

  return (
    <>
      <FilterBar
        active={!!(p.state || p.q)}
        onClear={p.clearFilters}
        trailing={
          <label className="flex items-center gap-2 text-sm text-muted">
            <Switch checked={p.compact} onCheckedChange={(c) => p.update({ compact: c })} />
            {t('table.density')}
          </label>
        }
      >
        <StatusChips
          label={t('freshness.state.label')}
          value={p.state}
          onChange={(state) => p.update({ state })}
          chips={FRESHNESS_STATES.map((s) => ({
            value: s, label: t(`freshness.state.${s}`), count: data?.stateCounts[s] ?? 0, icon: freshnessStyle[s].icon,
          }))}
        />
        <SearchInput
          value={p.q}
          onChange={(v) => p.update({ q: v })}
          label={t('freshness.search.label')}
          placeholder={t('freshness.search.placeholder')}
        />
      </FilterBar>

      <TabStatus
        asOf={data?.asOf}
        stale={data?.snapshotStale}
        ageSeconds={data?.evaluationAgeSeconds}
        countText={countText}
        settled={!!data && !q.isFetching}
      />
      <QueryPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        total={data?.total ?? 0}
        shown={data?.items.length ?? 0}
        filtersActive={!!(p.state || p.q)}
        scopeActive={global.count > 0}
        columns={columns.length}
        copy={{
          empty: ['freshness.empty.title', 'freshness.empty.body'],
          filtered: ['freshness.empty.filtered.title', 'freshness.empty.filtered.body'],
          page: ['freshness.empty.page.title', 'freshness.empty.page.body'],
        }}
        onRetry={() => void q.refetch()}
        onClear={clearAll}
        onFirstPage={p.resetPage}
      >
        {data && (
          <>
            <DataTable
              label={t('freshness.table.label')}
              columns={columns}
              rows={data.items}
              rowKey={(i) => i.key}
              rowRail={(i) => (i.state === 'fresh' ? undefined : freshnessStyle[i.state].rail)}
              onRowOpen={(i) => { lastOpened.current = i.key; p.update({ asset: i.key }) }}
              selectedKey={p.asset}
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

      <FreshnessDrawer
        open={p.asset !== undefined}
        item={openItem}
        loading={q.isPending}
        onClose={() => p.update({ asset: null })}
        onCloseFocus={() => focusRow(lastOpened.current)}
        onViewGap={onViewGap}
      />
    </>
  )
}
