import { Loader2 } from 'lucide-react'
import { useId, useState } from 'react'
import { isEmailNotSent } from '@/api/adminErrors'
import { useInvite } from '@/api/hooks/useAdminUsers'
import { useRoles } from '@/api/hooks/useRoles'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { LoadingSkeleton } from '@/components/states'
import { t } from '@/lib/i18n'
import { fromLocalInput } from './dateInput'

function Form({ onDone, onEmailFailed, onCancel }: { onDone: () => void; onEmailFailed: (email: string) => void; onCancel: () => void }) {
  const id = useId()
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const [expires, setExpires] = useState('')
  const [touched, setTouched] = useState(false)
  const [openedAt] = useState(() => Date.now())
  const roles = useRoles()
  const m = useInvite()

  const required = !email.trim() || !email.includes('@') || !name.trim()
  const expiresPast = !!expires && new Date(expires).getTime() <= openedAt
  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (required || expiresPast) return
    const addr = email.trim()
    m.mutate(
      { email: addr, displayName: name.trim(), roleNames: picked, expiresAt: fromLocalInput(expires) ?? undefined },
      // 503: the pending user and token exist, only the email failed. The page explains and points at Resend.
      { onSuccess: onDone, onError: (err) => { if (isEmailNotSent(err)) { onEmailFailed(addr); onDone() } } },
    )
  }
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-email`}>{t('users.invite.email')}</Label>
        <Input id={`${id}-email`} type="email" dir="ltr" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={touched && (!email.trim() || !email.includes('@'))} autoFocus />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-name`}>{t('users.invite.name')}</Label>
        <Input id={`${id}-name`} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} aria-invalid={touched && !name.trim()} />
      </div>
      {touched && required && <p role="alert" className="text-sm text-critical">{t('users.invite.required')}</p>}
      <fieldset className="space-y-1.5">
        <legend className="text-sm font-medium">{t('users.invite.roles')}</legend>
        <p className="text-xs text-muted">{t('users.invite.rolesHint')}</p>
        {roles.isPending && <LoadingSkeleton rows={2} />}
        {roles.data?.roles.length === 0 && <p className="text-sm text-muted">{t('user.access.rolesEmpty')}</p>}
        <ul className="grid gap-1">
          {roles.data?.roles.map((r) => (
            <li key={r.id}>
              <label className="flex cursor-pointer items-center gap-2 text-sm">
                <Checkbox checked={picked.includes(r.name)} onChange={(e) => setPicked(e.target.checked ? [...picked, r.name] : picked.filter((n) => n !== r.name))} />
                {r.name}
              </label>
            </li>
          ))}
        </ul>
      </fieldset>
      <div className="space-y-1.5">
        <Label htmlFor={`${id}-exp`}>{t('users.invite.expires')}</Label>
        <Input id={`${id}-exp`} type="datetime-local" dir="ltr" value={expires} onChange={(e) => setExpires(e.target.value)} aria-invalid={expiresPast} aria-describedby={`${id}-exp-hint`} className="w-60" />
        <p id={`${id}-exp-hint`} className={expiresPast ? 'text-xs text-critical' : 'text-xs text-muted'}>{expiresPast ? t('users.invite.expiresPast') : t('users.invite.expires.hint')}</p>
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={m.isPending}>{t('admin.confirm.cancel')}</Button>
        <Button type="submit" disabled={m.isPending} aria-busy={m.isPending}>
          {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
          {t('admin.action.invite')}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Invite dialog. The invitation link is never shown: the result is only "Invitation emailed" (toast). */
export function InviteDialog({ open, onOpenChange, onEmailFailed }: { open: boolean; onOpenChange: (o: boolean) => void; onEmailFailed: (email: string) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('users.invite.title')}</DialogTitle>
          <DialogDescription>{t('users.invite.body')}</DialogDescription>
        </DialogHeader>
        {open && <Form onDone={() => onOpenChange(false)} onEmailFailed={onEmailFailed} onCancel={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}
