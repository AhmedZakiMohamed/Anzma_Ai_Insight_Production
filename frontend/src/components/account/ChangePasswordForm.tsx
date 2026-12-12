import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CircleCheck, TriangleAlert } from 'lucide-react'
import { useChangePassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { PasswordField } from '@/components/auth/PasswordField'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { useCountdown } from '@/lib/useCountdown'

const MIN_LENGTH = 12

interface Errors { current?: string; password?: string; confirm?: string; form?: string }

/** Maps a failed request to a field or form error. The server's policy message is shown as is. */
function serverErrors(error: unknown): Errors {
  if (!isApiError(error)) return { form: t('account.change.error.generic') }
  if (error.status === 0) return { form: t('account.error.network') }
  if (error.code === 'AUTH_INVALID_CREDENTIALS') return { current: t('account.change.wrong') }
  if (error.code === 'AUTH_PASSWORD_POLICY') return { password: error.message }
  if (error.code === 'AUTH_RATE_LIMITED')
    return { form: error.retryAfter ? tf('account.error.rateLimited', { n: error.retryAfter }) : t('account.error.rateLimited.unknown') }
  return { form: t('account.change.error.generic') }
}

/** Current + new + confirm. Client checks are a convenience: the server stays authoritative. */
export function ChangePasswordForm() {
  const change = useChangePassword()
  const [current, setCurrent] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState<Errors>({})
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
    if (change.isPending || wait > 0) return
    setDone(false)
    const next: Errors = {}
    if (!current) next.current = t('account.change.required')
    else if (password.length < MIN_LENGTH) next.password = t('account.password.tooShort')
    else if (confirm !== password) next.confirm = t('account.password.mismatch')
    setErrors(next)
    if (next.current || next.password || next.confirm) return
    change.mutate({ current_password: current, new_password: password }, {
      onSuccess: () => { setCurrent(''); setPassword(''); setConfirm(''); setDone(true) },
      onError: (err) => {
        setErrors(serverErrors(err))
        if (isApiError(err) && err.status === 429) setUntil(Date.now() + (err.retryAfter ?? 60) * 1000)
      },
    })
  }

  return (
    <form onSubmit={onSubmit} noValidate className="max-w-sm space-y-4">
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
      <Button type="submit" disabled={change.isPending || wait > 0}>
        {change.isPending ? t('account.change.submitting') : wait > 0 ? tf('account.change.wait', { n: wait }) : t('account.change.submit')}
      </Button>
    </form>
  )
}
