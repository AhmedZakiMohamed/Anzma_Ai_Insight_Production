import { useSearchParams } from 'react-router'
import { useDeviceList } from '@/api/hooks/useDevices'
import type { DeviceProblem, SilentDevice } from '@/api/models/devices'
import { AdminPanel, type EmptyCopy } from '@/components/admin/AdminPanel'
import { systemLabel } from '@/components/admin/scopeText'
import { DataTable, type Column } from '@/components/data/DataTable'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { PageHeader } from '@/components/ui/PageHeader'
import { panelId, tabId, TabList } from '@/components/ui/TabList'
import { formatDateTime, formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { useDrawerParam } from '../admin/useDrawerParam'
import { DeviceDrawer } from './DeviceDrawer'

const PAGE_SIZES = [25, 50, 100] as const
const DAYS = ['7', '30', '90'] as const
const VIEWS = ['problems', 'silent'] as const

type Row = DeviceProblem | SilentDevice

const base: Column<Row>[] = [
  { key: 'device', header: t('device.col.device'), primary: true, cell: (r) => r.asset_name },
  { key: 'building', header: t('ticket.field.building'), cell: (r) => r.building_code },
  { key: 'system', header: t('ticket.field.system'), cell: (r) => systemLabel(r.system_code) },
]
const tail: Column<Row>[] = [
  { key: 'engineer', header: t('device.col.engineer'), cell: (r) => r.engineer ?? t('common.dash') },
  { key: 'ticket', header: t('device.col.ticket'), cell: (r) => (r.ticket ? `${r.ticket.number} · ${t(`ticket.status.${r.ticket.status}`)}` : t('common.dash')) },
]
const problemColumns: Column<Row>[] = [
  ...base,
  {
    key: 'state', header: t('device.col.state'),
    cell: (r) => {
      const down = (r as DeviceProblem).state === 'disconnected'
      return <span className={down ? 'font-medium text-critical' : undefined}>{t(down ? 'device.state.disconnected' : 'device.state.back_online')}</span>
    },
  },
  { key: 'since', header: t('device.col.since'), cell: (r) => { const at = (r as DeviceProblem).down_since; return at ? formatDateTime(at) : t('common.dash') } },
  { key: 'drops', header: t('device.col.drops'), cell: (r) => formatNumber((r as DeviceProblem).disconnections) },
  { key: 'advice', header: t('device.col.advice'), cell: (r) => { const a = (r as DeviceProblem).advice; return a ? t(`device.advice.${a}`) : t('common.dash') } },
  ...tail,
]
const silentColumns: Column<Row>[] = [
  ...base,
  { key: 'last', header: t('device.col.lastData'), cell: (r) => formatDateTime((r as SilentDevice).last_data_at) },
  ...tail,
]

export function DeviceProblemsPage() {
  const [params, setParams] = useSearchParams()
  const view = VIEWS.find((v) => v === params.get('view')) ?? 'problems'
  const days = DAYS.find((d) => d === params.get('days'))
  const building = params.get('building') || undefined
  const system = params.get('system') || undefined
  const limit = PAGE_SIZES.find((n) => String(n) === params.get('limit')) ?? PAGE_SIZES[0]
  const rawOffset = Number(params.get('offset'))
  const offset = Number.isInteger(rawOffset) && rawOffset > 0 ? rawOffset : 0
  const update = (patch: Record<string, string | number | undefined>) =>
    setParams((prev) => {
      const p = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) {
        if (v === undefined || v === 0) p.delete(k)
        else p.set(k, String(v))
      }
      return p
    }, { replace: true })

  const q = useDeviceList({ view, building, system, days: view === 'problems' && days ? Number(days) : undefined, limit, offset })
  const data = q.data
  const [deviceId, openDevice] = useDrawerParam('device')
  const columns = view === 'problems' ? problemColumns : silentColumns
  const n = data?.total ?? 0
  const countText = data ? tf(n === 1 ? 'device.count.one' : 'device.count.other', { n: formatNumber(n) }) : ''
  const filtered = !!(building || system || days)
  const clear = () => update({ building: undefined, system: undefined, days: undefined, offset: 0 })
  const empty: EmptyCopy | undefined = !data || data.items.length > 0 ? undefined
    : filtered ? { title: t('device.empty.filtered.title'), body: t('device.empty.filtered.body') }
    : { title: t(`device.empty.${view}.title`), body: t(`device.empty.${view}.body`) }

  return (
    <div className="space-y-4">
      <PageHeader title={t('page.devices.title')} subtitle={countText} subtitleHidden mockModule="equipment" />
      <TabList label={t('page.devices.title')} value={view} onChange={(v) => update({ view: v, offset: 0 })}
        tabs={VIEWS.map((v) => ({ value: v, label: t(`device.view.${v}`) }))} />
      <FilterBar active={filtered} onClear={clear}>
        <FilterSelect label={t('ticket.field.building')} value={building}
          options={(data?.buildings ?? []).map((b) => ({ value: b, label: b }))} onChange={(v) => update({ building: v, offset: 0 })} />
        <FilterSelect label={t('ticket.field.system')} value={system}
          options={(data?.systems ?? []).map((s) => ({ value: s, label: systemLabel(s) }))} onChange={(v) => update({ system: v, offset: 0 })} />
        {view === 'problems' && (
          <FilterSelect label={t('device.filter.period')} value={days}
            options={DAYS.map((d) => ({ value: d, label: tf('device.filter.days', { n: d }) }))} onChange={(v) => update({ days: v, offset: 0 })} />
        )}
      </FilterBar>
      {view === 'silent' && <p className="text-sm text-muted">{t('device.silent.note')}</p>}
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <div role="tabpanel" id={panelId(view)} aria-labelledby={tabId(view)}>
        <AdminPanel pending={q.isPending} error={q.error} hasData={!!data} empty={empty} columns={columns.length} onRetry={() => void q.refetch()}>
          {data && (
            <>
              <DataTable label={t(`device.view.${view}`)} columns={columns} rows={data.items} rowKey={(r) => r.asset_id}
                onRowOpen={(r) => openDevice(r.asset_id)} selectedKey={deviceId} busy={q.isPlaceholderData} />
              <TablePagination offset={offset} limit={limit} shown={data.items.length} total={n} pageSizes={PAGE_SIZES} onChange={update} />
            </>
          )}
        </AdminPanel>
      </div>
      <DeviceDrawer id={deviceId} item={data?.items.find((r) => r.asset_id === deviceId)} onClose={() => openDevice(null)} />
    </div>
  )
}
