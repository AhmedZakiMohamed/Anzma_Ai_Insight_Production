import { useMyOpenTickets } from '@/api/hooks/useTickets'
import { AdminPanel } from '@/components/admin/AdminPanel'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { ticketColumns } from './ticketColumns'
import { soonestFirst } from './ticketLogic'
import { TicketDrawer } from './TicketDrawer'
import { TicketTable } from './TicketTable'
import { useTicketDrawer } from './useTicketDrawer'

/** The server's own maximum page; the subtitle says so when there are more. */
const PAGE = 200

export function MyTicketsPage() {
  const q = useMyOpenTickets(PAGE)
  const data = q.data
  const { ticketId, open, close, restoreFocus } = useTicketDrawer()
  const countText = !data ? '' : data.items.length < data.total
    ? tf('ticket.count.partial', { n: formatNumber(data.items.length), total: formatNumber(data.total) })
    : tf(data.total === 1 ? 'ticket.count.one' : 'ticket.count.other', { n: formatNumber(data.total) })

  return (
    <div className="space-y-4">
      <PageHeader title={t('page.myTickets.title')} mockModule="tickets" subtitle={countText} subtitleHidden />
      <p className="sr-only" aria-live="polite" role="status">{q.isFetching ? '' : countText}</p>
      <AdminPanel
        pending={q.isPending}
        error={q.error}
        hasData={!!data}
        empty={data && data.items.length === 0 ? { title: t('ticket.empty.mine.title'), body: t('ticket.empty.mine.body') } : undefined}
        columns={ticketColumns.length}
        onRetry={q.refetch}
      >
        {data && <TicketTable label={t('page.myTickets.title')} rows={soonestFirst(data.items)} selected={ticketId} onOpen={open} />}
      </AdminPanel>
      <TicketDrawer id={ticketId} onClose={close} onCloseFocus={restoreFocus} />
    </div>
  )
}
