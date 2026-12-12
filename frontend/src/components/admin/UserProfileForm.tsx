import { Loader2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { usePatchUser, type UserProfilePatch } from '@/api/hooks/useAdminUsers'
import { isForbidden } from '@/api/errors'
import type { AdminUser } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { formatDateTime } from '@/lib/format'
import { t } from '@/lib/i18n'
import { fromLocalInput, toLocalInput } from './dateInput'
import { usePermissions } from '@/api/hooks/usePermissions'
import { DisabledReason } from './DisabledReason'
import { RoleChip } from './RoleChip'

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}
const when = (iso: string | null) => (iso ? <time dateTime={iso} dir="ltr">{formatDateTime(iso)}</time> : t('common.dash'))

/** Profile fields only (PATCH). Roles, permissions and scopes are saved from the Access tab. */
export function UserProfileForm({ user, onDirty }: { user: AdminUser; onDirty: (d: boolean) => void }) {
  const id = useId()
  const [name, setName] = useState(user.displayName)
  const [email, setEmail] = useState(user.email)
  const [expires, setExpires] = useState(toLocalInput(user.expiresAt))
  const [touched, setTouched] = useState(false)
  const m = usePatchUser()

  const nameChanged = name.trim() !== user.displayName
  const emailChanged = email.trim() !== user.email
  const savedExpiry = toLocalInput(user.expiresAt)
  // An empty value never counts as a change: PATCH expires_at: null probably does not clear it (docs/draft-shapes.md).
  const expiresChanged = expires !== '' && expires !== savedExpiry
  const dirty = nameChanged || emailChanged || expiresChanged
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  const invalid = !name.trim() || !email.trim().includes('@')

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (invalid || !dirty) return
    const patch: UserProfilePatch = {}
    if (nameChanged) patch.displayName = name.trim()
    if (emailChanged) patch.email = email.trim()
    if (expiresChanged) patch.expiresAt = fromLocalInput(expires) ?? undefined
    m.mutate({ id: user.id, label: user.displayName, patch })
  }
  const revert = () => { setName(user.displayName); setEmail(user.email); setExpires(savedExpiry); setTouched(false) }
  const denied = usePermissions().denyReason('users.manage')
  const forbidden = !!denied || isForbidden(m.error)

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-name`}>{t('user.field.name')}</Label>
          <Input id={`${id}-name`} value={name} onChange={(e) => setName(e.target.value)} aria-invalid={touched && !name.trim()} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-email`}>{t('user.field.email')}</Label>
          <Input id={`${id}-email`} type="email" dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={touched && !email.trim().includes('@')} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${id}-exp`}>{t('user.field.expires')}</Label>
          <Input id={`${id}-exp`} type="datetime-local" dir="ltr" value={expires} onChange={(e) => setExpires(e.target.value)} onBlur={() => { if (!expires && savedExpiry) setExpires(savedExpiry) }} aria-describedby={`${id}-exp-hint`} className="w-60" />
          <p id={`${id}-exp-hint`} className="text-xs text-muted">{t('user.profile.expires.hint')}</p>
        </div>
        {touched && invalid && <p role="alert" className="text-sm text-critical">{t('user.profile.required')}</p>}
        <div className="flex items-center gap-2">
          <DisabledReason reason={denied ?? (forbidden ? t('admin.action.forbidden') : undefined)}>
            <Button type="submit" disabled={!dirty || m.isPending || forbidden} aria-busy={m.isPending}>
              {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
              {t('admin.action.saveProfile')}
            </Button>
          </DisabledReason>
          <Button type="button" variant="outline" disabled={!dirty || m.isPending} onClick={revert}>{t('admin.revert')}</Button>
          <span role="status" className="text-sm text-muted">{dirty ? t('admin.dirty') : ''}</span>
        </div>
      </div>
      <hr className="border-border" />
      <dl className="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-1.5 text-sm">
        <Row label={t('user.field.created')}>{when(user.createdAt)}</Row>
        <Row label={t('user.field.lastLogin')}>{user.lastLoginAt ? when(user.lastLoginAt) : t('users.never')}</Row>
        {user.disabledAt && <Row label={t('user.field.disabledAt')}>{when(user.disabledAt)}</Row>}
        <Row label={t('user.field.roles')}>
          {user.roles.length ? <span className="flex flex-wrap gap-1">{user.roles.map((r) => <RoleChip key={r.id} name={r.name} />)}</span> : t('users.noRoles')}
        </Row>
      </dl>
    </form>
  )
}
