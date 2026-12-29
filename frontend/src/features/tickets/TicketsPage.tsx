import { Plus } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useTickets } from '@/api/hooks/useTickets'
import { AdminPanel, type EmptyCopy } from '@/components/admin/AdminPanel'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { TablePagination } from '@/components/data/TablePagination'
import { FilterBar } from '@/components/filters/FilterBar'
import { FilterSelect } from '@/components/filters/FilterSelect'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { RequestDialog } from './RequestDialog'
import { ticketColumns } from './ticketColumns'
import { TICKET_STATUSES } from './ticketLogic'
import { TicketDrawer } from './TicketDrawer'
import { TicketTable } from './TicketTable'
import { useTicketDrawer } from './useTicketDrawer'

const PAGE_SIZES = [25, 50, 100] as const

export function TicketsPage() {
  const [params, setParams] = useSearchParams()
  const status = TICKET_STATUSES.find((s) => s === params.get('status'))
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

  const q = useTickets({ status, limit, offset })
  const data = q.data
  const { ticketId, open, close, restoreFocus } = useTicketDrawer()
  const [creating, setCreating] = useState(false)
  const denied = usePermissions().denyReason('tickets.create')

  const n = data?.total ?? 0
  const countText = data ? tf(n === 1 ? 'ticket.count.one' : 'ticket.count.other', { n: formatNumber(n) }) : ''
  const clear = () => update({ status: undefined, offset: 0 })
  const empty: EmptyCopy | undefined = !data || data.items.length > 0 ? undefined
    : offset > 0 ? { title: t('ticket.empty.page.title'), body: t('ticket.empty.page.body'), action: <Button variant="outline" size="sm" onClick={() => update({ offset: 0 })}>{t('ticket.empty.page.action')}</Button> }
    : status ? { title: t('ticket.empty.filtered.title'), body: t('ticket.empty.filtered.body'), action: <Button variant="outline" size="sm" onClick={clear}>{t('filter.clear')}</Button> }
    : { title: t('ticket.empty.title'), body: t('ticket.empty.body') }

  return (
    <div className="space-y-4">
      <PageHeader
        title={t('page.tickets.title')} mockModule="tickets" subtitle={countText} subtitleHidden
        actions={
          <DisabledReason reason={denied}>
            <Button disabled={!!denied} onClick={() => setCreating(true)}><Plus aria-hidden />{t('ticket.request.action')}</Button>
          </DisabledReason>
        }
      />
      <FilterBar active={!!status} onClear={clear}>
        <FilterSelect
          label={t('ticket.status.label')} value={status}
          options={TICKET_STATUSES.map((s) => ({ value: s, label: t(`ticket.status.${s}`) }))}
          onChange={(v) => update({ status: v, offset: 0 })}
        />
      </FilterBar>
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <AdminPanel pending={q.isPending} error={q.error} hasData={!!data} empty={empty} columns={ticketColumns.length} onRetry={() => void q.refetch()}>
        {data && (
          <>
            <TicketTable label={t('page.tickets.title')} rows={data.items} selected={ticketId} busy={q.isPlaceholderData} onOpen={open} />
            <TablePagination offset={offset} limit={limit} shown={data.items.length} total={n} pageSizes={PAGE_SIZES} onChange={update} />
          </>
        )}
      </AdminPanel>
      <RequestDialog open={creating} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); open(id) }} />
      <TicketDrawer id={ticketId} onClose={close} onCloseFocus={restoreFocus} />
    </div>
  )
}
