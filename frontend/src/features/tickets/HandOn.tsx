import { useId, useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { t } from '@/lib/i18n'
import { canSend } from './ticketLogic'

/** Choose a person or a team and say why. */
export function PickReason({ title, pickLabel, button, options, pending, onSend }: {
  title: string
  pickLabel: string
  button: string
  options: { value: number; label: string }[]
  pending: boolean
  onSend: (value: number, reason: string) => void
}) {
  const id = useId()
  const [value, setValue] = useState('')
  const [reason, setReason] = useState('')
  const ready = value !== '' && canSend(reason)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (ready && !pending) onSend(Number(value), reason.trim())
  }
  return (
    <form onSubmit={submit} className="space-y-2">
      <h2 className="text-base font-semibold">{title}</h2>
      <Label htmlFor={`${id}-pick`}>{pickLabel}</Label>
      <Select value={value} onValueChange={setValue}>
        <SelectTrigger id={`${id}-pick`} className="w-full"><SelectValue /></SelectTrigger>
        <SelectContent>{options.map((o) => <SelectItem key={o.value} value={String(o.value)}>{o.label}</SelectItem>)}</SelectContent>
      </Select>
      <Label htmlFor={`${id}-reason`}>{t('ticket.handOver.reason')}</Label>
      <Textarea id={`${id}-reason`} value={reason} maxLength={2000} required onChange={(e) => setReason(e.target.value)} />
      <Button type="submit" size="sm" variant="outline" disabled={!ready || pending}>{button}</Button>
    </form>
  )
}

export function DueForm({ pending, onSave }: { pending: boolean; onSave: (dueAt: string) => void }) {
  const id = useId()
  const [due, setDue] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (due && !pending) onSave(new Date(due).toISOString())
  }
  return (
    <form onSubmit={submit} className="space-y-1.5">
      <Label htmlFor={id}>{t('ticket.due.change')}</Label>
      <Input id={id} type="datetime-local" value={due} required onChange={(e) => setDue(e.target.value)} />
      <Button type="submit" size="sm" variant="outline" disabled={!due || pending}>{t('ticket.due.save')}</Button>
    </form>
  )
}
