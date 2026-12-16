import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CircleCheck, TriangleAlert } from 'lucide-react'
import { useChangePassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { PasswordField } from '@/components/auth/PasswordField'
import { Button } from '@/components/ui/button'
import { checkNewPassword, serverPasswordErrors, type PasswordErrors } from '@/components/auth/passwordErrors'
import { t, tf } from '@/lib/i18n'
import { useCountdown } from '@/lib/useCountdown'

/**
 * Failed change -> field or form error. 403 AUTH_CURRENT_PASSWORD_INCORRECT is a field error on the current password (a wrong password is
 * never a 401). 401 means the session itself ended (client.ts already goes to the sign-in page). Policy, rate limit and the rest go
 * through the shared mapping. Nothing here includes a password.
 */
function serverErrors(error: unknown): PasswordErrors {
  if (isApiError(error)) {
    if (error.code === 'AUTH_CURRENT_PASSWORD_INCORRECT') return { current: t('account.change.wrong') }
    if (error.status === 401) return { form: t('account.change.session') }
    if (error.code === 'AUTH_PASSWORD_NOT_LOCAL') return { form: t('account.change.notLocal') }
    if (error.code === 'AUTH_ACCOUNT_LOCKED')
      return { form: error.retryAfter ? tf('account.error.rateLimited', { n: error.retryAfter }) : t('account.change.locked') }
  }
  return serverPasswordErrors(error, t('account.change.error.generic'))
}

/** Current + new + confirm. Client checks are a convenience: the server stays authoritative. */
export function ChangePasswordForm() {
  const change = useChangePassword()
  const [current, setCurrent] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState<PasswordErrors>({})
  const [done, setDone] = useState(false)
  const [until, setUntil] = useState(0)
  const wait = useCountdown(until)
  const currentRef = useRef<HTMLInputElement>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const confirmRef = useRef<HTMLInputElement>(null)
  const formErrorRef = useRef<HTMLDivElement>(null)

  // Focus moves to the first error each time errors change.
  useEffect(() => {
    if (errors.current) currentRef.current?.focus()
    else if (errors.password) passwordRef.current?.focus()
    else if (errors.confirm) confirmRef.current?.focus()
    else if (errors.form) formErrorRef.current?.focus()
  }, [errors])

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (change.isPending || wait > 0) return   // no duplicate submissions
    setDone(false)
    const next: PasswordErrors = current ? checkNewPassword(password, confirm) : { current: t('account.change.required') }
    setErrors(next)
    if (next.current || next.password || next.confirm) return
    const body = { current_password: current, new_password: password }
    setErrors({})
    change.mutate(body, {
      onSuccess: () => { setCurrent(''); setPassword(''); setConfirm(''); setDone(true) },   // no password stays in the form
      onError: (err) => {
        const mapped = serverErrors(err)
        // A rejected current password is cleared (it must be typed again); the new one stays so a policy error can be fixed in place.
        if (mapped.current) setCurrent('')
        setErrors(mapped)
        if (isApiError(err) && err.status === 429 && err.retryAfter) setUntil(Date.now() + err.retryAfter * 1000)
      },
    })
  }

  return (
    <form onSubmit={onSubmit} noValidate className="max-w-sm">
     <div className="space-y-4">
      {done && (
        <p role="status" className="flex items-start gap-2 rounded-sm bg-ok-bg p-3 text-ok">
          <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{t('account.change.success')}</span>
        </p>
      )}
      {errors.form && (
        <div ref={formErrorRef} tabIndex={-1} role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical focus-visible:outline-offset-2">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{errors.form}</span>
        </div>
      )}
      <PasswordField id="current-password" inputRef={currentRef} autoComplete="current-password"
        label={t('account.change.current')} value={current} onChange={setCurrent} error={errors.current} />
      <PasswordField id="new-password" inputRef={passwordRef} label={t('account.password.label')}
        hint={t('account.password.hint')} value={password} onChange={setPassword} error={errors.password} />
      <PasswordField id="confirm-password" inputRef={confirmRef} label={t('account.password.confirm')}
        value={confirm} onChange={setConfirm} error={errors.confirm} />
      <Button type="submit" disabled={change.isPending || wait > 0} aria-busy={change.isPending}>
        {change.isPending ? t('account.change.submitting') : wait > 0 ? tf('account.change.wait', { n: wait }) : t('account.change.submit')}
      </Button>
     </div>
    </form>
  )
}
