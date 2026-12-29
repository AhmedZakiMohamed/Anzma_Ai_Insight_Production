import { MailWarning } from 'lucide-react'
import type { Ticket } from '@/api/models/tickets'
import type { Column } from '@/components/data/DataTable'
import { t } from '@/lib/i18n'
import { personName } from '../teams/teamLogic'
import { DueCountdown, Escalated, PriorityLabel, TicketStatusLabel } from './TicketBits'

/** Columns hidden on narrow screens are all in the drawer. */
export const ticketColumns: Column<Ticket>[] = [
  {
    key: 'title',
    primary: true,
    header: t('ticket.col.title'),
    className: 'w-full max-w-0 min-w-56',
    cell: (r) => (
      <span className="flex items-center gap-2">
        <span className="shrink-0 text-muted" dir="ltr">{r.number}</span>
        <span className="truncate font-medium" title={r.title}>{r.title}</span>
        {r.email_not_sent && (
          <span className="shrink-0 text-warning" title={t('ticket.emailNotSent')}>
            <MailWarning className="size-3.5" aria-hidden /><span className="sr-only">{t('ticket.emailNotSent')}</span>
          </span>
        )}
      </span>
    ),
  },
  {
    key: 'status',
    header: t('ticket.status.label'),
    cell: (r) => <span className="flex flex-wrap items-center gap-2"><TicketStatusLabel status={r.status} />{r.escalated && <Escalated />}</span>,
  },
  { key: 'priority', header: t('ticket.field.priority'), hideBelow: 'md', cell: (r) => <PriorityLabel priority={r.priority} /> },
  { key: 'building', header: t('ticket.field.building'), hideBelow: 'lg', cell: (r) => r.building_code ?? t('common.na') },
  { key: 'team', header: t('ticket.field.team'), hideBelow: 'lg', cell: (r) => r.team_name },
  { key: 'owner', header: t('ticket.col.owner'), hideBelow: 'md', cell: (r) => (r.owner ? personName(r.owner) : t('ticket.nobody')) },
  { key: 'due', header: t('ticket.col.due'), cell: (r) => <DueCountdown dueAt={r.due_at} resolvedAt={r.resolved_at} /> },
]
