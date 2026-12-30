import { useId, useState, type FormEvent } from 'react'
import type { TicketDetail } from '@/api/models/tickets'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { t } from '@/lib/i18n'
import { personName } from '../teams/teamLogic'

/** Owner (one) and helpers, chosen among the people the server lists as assignable. */
export function AssignForm({ ticket, pending, onSave }: {
  ticket: TicketDetail
  pending: boolean
  onSave: (owner: number, helpers: number[]) => void
}) {
  const id = useId()
  const known = new Set(ticket.assignable.map((p) => p.user_id))
  const canHelp = new Set([...ticket.helper_candidates, ...ticket.helpers].map((p) => p.user_id))
  const candidates = [...ticket.helper_candidates, ...ticket.helpers.filter((h) => !ticket.helper_candidates.some((c) => c.user_id === h.user_id))]
  const [owner, setOwner] = useState(() => (ticket.owner && known.has(ticket.owner.user_id) ? ticket.owner.user_id : undefined))
  const [helpers, setHelpers] = useState(() => ticket.helpers.map((p) => p.user_id).filter((u) => canHelp.has(u)))
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (owner !== undefined) onSave(owner, helpers.filter((u) => u !== owner))
  }
  return (
    <form onSubmit={submit} className="space-y-3">
      <h2 className="text-base font-semibold">{t('ticket.action.assign')}</h2>
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-owner`}>{t('ticket.field.owner')}</Label>
        <Select value={owner === undefined ? '' : String(owner)} onValueChange={(v) => setOwner(Number(v))}>
          <SelectTrigger id={`${id}-owner`} className="w-full"><SelectValue placeholder={t('ticket.nobody')} /></SelectTrigger>
          <SelectContent>{ticket.assignable.map((p) => <SelectItem key={p.user_id} value={String(p.user_id)}>{personName(p)}</SelectItem>)}</SelectContent>
        </Select>
      </div>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t('ticket.field.helpers')}</legend>
        {candidates.filter((p) => p.user_id !== owner).map((p) => (
          <label key={p.user_id} className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={helpers.includes(p.user_id)}
              onChange={(e) => setHelpers((h) => (e.target.checked ? [...h, p.user_id] : h.filter((u) => u !== p.user_id)))}
            />
            {personName(p)}
          </label>
        ))}
      </fieldset>
      <Button type="submit" size="sm" variant="outline" disabled={pending || owner === undefined}>{t('ticket.action.saveAssign')}</Button>
    </form>
  )
}
