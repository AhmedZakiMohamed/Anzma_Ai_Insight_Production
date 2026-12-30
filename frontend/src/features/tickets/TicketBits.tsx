import { ArrowUpCircle, CircleAlert, CircleCheck, CircleDashed, CircleDot, Hourglass, MailWarning, type LucideIcon } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { TicketPriority, TicketStatus } from '@/api/models/tickets'
import { formatDateTime, formatDuration } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { dueState } from './ticketLogic'

const STATUS_ICON: Record<TicketStatus, LucideIcon> = { new: CircleDashed, in_progress: CircleDot, waiting: Hourglass, resolved: CircleCheck }

export function TicketStatusLabel({ status }: { status: TicketStatus }) {
  const Icon = STATUS_ICON[status] ?? CircleDashed
  return <span className="inline-flex items-center gap-1"><Icon className="size-3.5" aria-hidden />{t(`ticket.status.${status}`)}</span>
}

export function PriorityLabel({ priority }: { priority: TicketPriority }) {
  return (
    <span className={cn('inline-flex items-center gap-1', priority === 'urgent' && 'font-medium text-critical')}>
      {priority === 'urgent' && <CircleAlert className="size-3.5" aria-hidden />}
      {t(`ticket.priority.${priority}`)}
    </span>
  )
}

export function Escalated() {
  return <span className="inline-flex items-center gap-1 font-medium text-critical"><ArrowUpCircle className="size-3.5" aria-hidden />{t('ticket.escalated')}</span>
}

export function EmailNotSent() {
  return <span className="inline-flex items-center gap-1 text-warning"><MailWarning className="size-3.5" aria-hidden />{t('ticket.emailNotSent')}</span>
}

/** Countdown to the due time, "Late by" after it; frozen at the resolve time. The due time is in the tooltip. */
export function DueCountdown({ dueAt, resolvedAt }: { dueAt: string; resolvedAt: string | null }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (resolvedAt) return
    const timer = setInterval(() => setNow(Date.now()), 15_000)
    return () => clearInterval(timer)
  }, [resolvedAt])
  const s = dueState(dueAt, resolvedAt, now)
  if (!s) return <span className="text-muted">{t('common.na')}</span>
  const time = s.seconds < 60 ? t('ticket.due.underMinute') : formatDuration(s.seconds)
  const key = s.done ? (s.late ? 'ticket.due.lateDone' : 'ticket.due.early') : s.late ? 'ticket.due.late' : 'ticket.due.left'
  return (
    <time dateTime={dueAt} title={formatDateTime(dueAt)} className={cn('tabular-nums', s.late && !s.done && 'font-medium text-critical')}>
      {tf(key, { time })}
    </time>
  )
}
