import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useDeviceHistory, useDeviceReview, useDeviceTicket } from '@/api/hooks/useDevices'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useTicketOptions } from '@/api/hooks/useTickets'
import type { DeviceProblem, SilentDevice } from '@/api/models/devices'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { ErrorState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { formatDateTime } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { PRIORITIES } from '../tickets/ticketLogic'

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="space-y-3 border-t border-border pt-4">
    <h2 className="text-base font-semibold">{title}</h2>
    {children}
  </section>
)

function TicketForm({ id, name }: { id: number; name: string }) {
  const uid = useId()
  const options = useTicketOptions(true)
  const create = useDeviceTicket(id)
  const [title, setTitle] = useState(tf('device.ticket.defaultTitle', { name }).slice(0, 200))
  const [team, setTeam] = useState('')
  const [priority, setPriority] = useState<string>('normal')
  const [notes, setNotes] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    create.mutate({ title, team_id: Number(team), priority, notes })
  }
  return (
    <form onSubmit={submit} className="grid gap-3">
      {options.isError && <p role="alert" className="text-sm text-critical">{tf('ticket.request.options', { message: options.error.message })}</p>}
      <div className="space-y-1.5">
        <Label htmlFor={`${uid}-title`}>{t('ticket.field.title')}</Label>
        <Input id={`${uid}-title`} required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${uid}-team`}>{t('ticket.field.team')}</Label>
          <Select value={team} onValueChange={setTeam}>
            <SelectTrigger id={`${uid}-team`} className="w-full"><SelectValue placeholder={t('ticket.request.team')} /></SelectTrigger>
            <SelectContent>{options.data?.teams.map((x) => <SelectItem key={x.id} value={String(x.id)}>{x.name}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${uid}-priority`}>{t('ticket.field.priority')}</Label>
          <Select value={priority} onValueChange={setPriority}>
            <SelectTrigger id={`${uid}-priority`} className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>{PRIORITIES.map((p) => <SelectItem key={p} value={p}>{t(`ticket.priority.${p}`)}</SelectItem>)}</SelectContent>
          </Select>
        </div>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`${uid}-notes`}>{t('ticket.field.notes')}</Label>
        <Textarea id={`${uid}-notes`} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </div>
      <Button type="submit" size="sm" className="justify-self-start" disabled={create.isPending || !team || !title.trim()}>{t('ticket.request.submit')}</Button>
    </form>
  )
}

function ReviewForm({ id, disconnected, onDone }: { id: number; disconnected: boolean; onDone: () => void }) {
  const uid = useId()
  const review = useDeviceReview(id)
  const [reason, setReason] = useState('')
  const denied = usePermissions().denyReason('tickets.manage')
  const act = (action: 'solved' | 'removed') => review.mutate({ action, reason }, { onSuccess: onDone })
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label htmlFor={uid}>{t('device.review.reason')}</Label>
        <Textarea id={uid} maxLength={2000} value={reason} disabled={!!denied} onChange={(e) => setReason(e.target.value)} />
      </div>
      <div className="flex flex-wrap gap-2">
        <DisabledReason reason={denied ?? (disconnected ? t('device.review.stillDisconnected') : undefined)}>
          <Button size="sm" disabled={!!denied || disconnected || review.isPending} onClick={() => act('solved')}>{t('device.review.solved')}</Button>
        </DisabledReason>
        <DisabledReason reason={denied}>
          <Button size="sm" variant="outline" disabled={!!denied || !reason.trim() || review.isPending} onClick={() => act('removed')}>{t('device.review.remove')}</Button>
        </DisabledReason>
      </div>
    </div>
  )
}

/** One device: all its disconnections, earlier fixes, a ticket, and solve / remove. `item` is its row, gone once it leaves the list. */
export function DeviceDrawer({ id, item, onClose }: { id: number | undefined; item: DeviceProblem | SilentDevice | undefined; onClose: () => void }) {
  const q = useDeviceHistory(id)
  const canTicket = usePermissions().can('tickets.create')
  const h = q.data
  const openTicket = h?.tickets.some((x) => x.id === item?.ticket?.id && x.status !== 'resolved')
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>{item?.asset_name ?? t('page.devices.title')}</SheetTitle>
          <SheetDescription>{item ? `${item.building_code} · ${item.asset_code}` : t('device.history.title')}</SheetDescription>
        </SheetHeader>
        {id !== undefined && (
          <div key={id} className="space-y-4 px-4 pb-6">
            {q.isPending && <LoadingSkeleton />}
            {q.isError && !h && <ErrorState bare error={q.error} onRetry={() => void q.refetch()} />}
            {h && (
              <>
                <Section title={t('device.history.title')}>
                  {h.outages.length === 0 && <p className="text-sm text-muted">{t('device.history.none')}</p>}
                  <ul className="space-y-1 text-sm tabular-nums">
                    {h.outages.map((o) => (
                      <li key={o.start}>{formatDateTime(o.start)} - {o.end ? formatDateTime(o.end) : t('device.history.stillDown')}</li>
                    ))}
                  </ul>
                </Section>
                <Section title={t('device.fixes.title')}>
                  {h.tickets.length === 0 && <p className="text-sm text-muted">{t('device.fixes.none')}</p>}
                  <ul className="space-y-2 text-sm">
                    {h.tickets.map((x) => (
                      <li key={x.id} className="rounded-md border border-border p-2">
                        <Link className="underline" to={`/tickets?ticket=${x.id}`}>{x.number}</Link> · {t(`ticket.status.${x.status}`)} · {x.title}
                        {x.reason && <p className="mt-1 break-words">{x.reason}</p>}
                      </li>
                    ))}
                  </ul>
                </Section>
                {h.reviews.length > 0 && (
                  <Section title={t('device.reviews.title')}>
                    <ul className="space-y-1 text-sm">
                      {h.reviews.map((r) => (
                        <li key={r.at} className="break-words">
                          {t(r.action === 'solved' ? 'device.review.wasSolved' : 'device.review.wasRemoved')} · {r.by ?? t('common.na')} · {formatDateTime(r.at)}
                          {r.reason && `: ${r.reason}`}
                        </li>
                      ))}
                    </ul>
                  </Section>
                )}
                {item && canTicket && !openTicket && (
                  <Section title={t('device.ticket.create')}><TicketForm id={id} name={item.asset_name} /></Section>
                )}
                {item && 'state' in item && (
                  <Section title={t('device.review.title')}>
                    <ReviewForm id={id} disconnected={item.state === 'disconnected'} onDone={onClose} />
                  </Section>
                )}
              </>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
