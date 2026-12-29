import { Loader2 } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { canSend } from './ticketLogic'

/** One required text and its button. The button stays disabled until something is written; the text survives a failed send. */
export function TextAction({ label, button, hint, emptyReason, pending, onSend }: {
  label: string
  button: string
  hint?: string
  emptyReason: string
  pending: boolean
  onSend: (text: string, done: () => void) => void
}) {
  const id = useId()
  const [text, setText] = useState('')
  const ready = canSend(text)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (ready && !pending) onSend(text.trim(), () => setText(''))
  }
  return (
    <form onSubmit={submit} className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Textarea id={id} value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} required aria-describedby={hint ? `${id}-hint` : undefined} />
      {hint && <p id={`${id}-hint`} className="text-xs text-muted">{hint}</p>}
      <DisabledReason reason={ready ? undefined : emptyReason}>
        <Button type="submit" size="sm" disabled={!ready || pending} aria-busy={pending}>
          {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {button}
        </Button>
      </DisabledReason>
    </form>
  )
}
