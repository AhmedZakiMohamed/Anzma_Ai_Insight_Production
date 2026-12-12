import { useEffect, useRef, useState, type FormEvent } from 'react'
import { TriangleAlert } from 'lucide-react'
import { isApiError } from '@/api/errors'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { PasswordField } from './PasswordField'

export type Purpose = 'reset' | 'accept'
const MIN_LENGTH = 12

interface Errors { password?: string; confirm?: string; form?: string }

/** Maps a failed request to a field or form error. The server's policy message is shown as is; no token ever appears here. */
function serverErrors(error: unknown): Errors {
  if (!isApiError(error)) return { form: t('account.error.generic') }
  if (error.status === 0) return { form: t('account.error.network') }
  if (error.code === 'AUTH_PASSWORD_POLICY') return { password: error.message }
  if (error.code === 'AUTH_RATE_LIMITED')
    return { form: error.retryAfter ? tf('account.error.rateLimited', { n: error.retryAfter }) : t('account.error.rateLimited.unknown') }
  return { form: t('account.error.generic') }
}

/** New password + confirmation, shared by reset-password and accept-invite. Client checks are a convenience: the server decides. */
export function SetPasswordForm({ purpose, pending, submit }: {
  purpose: Purpose
  pending: boolean
  /** Resolves through the callbacks; `onError` gets the raw error. */
  submit: (password: string, cb: { onError: (e: unknown) => void }) => void
}) {
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState<Errors>({})
  const passwordRef = useRef<HTMLInputElement>(null)
  const confirmRef = useRef<HTMLInputElement>(null)
  const formErrorRef = useRef<HTMLDivElement>(null)

  // Focus moves to the first error each time errors change.
  useEffect(() => {
    if (errors.password) passwordRef.current?.focus()
    else if (errors.confirm) confirmRef.current?.focus()
    else if (errors.form) formErrorRef.current?.focus()
  }, [errors])

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    const next: Errors = {}
    if (password.length < MIN_LENGTH) next.password = t('account.password.tooShort')
    else if (confirm !== password) next.confirm = t('account.password.mismatch')
    setErrors(next)
    if (next.password || next.confirm) return
    submit(password, { onError: (err) => setErrors(serverErrors(err)) })
  }

  return (
    <form onSubmit={onSubmit} noValidate className="space-y-4">
      {errors.form && (
        <div ref={formErrorRef} tabIndex={-1} role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical focus-visible:outline-offset-2">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{errors.form}</span>
        </div>
      )}
      <PasswordField
        id="new-password"
        inputRef={passwordRef}
        label={t('account.password.label')}
        hint={t('account.password.hint')}
        value={password}
        onChange={setPassword}
        error={errors.password}
      />
      <PasswordField
        id="confirm-password"
        inputRef={confirmRef}
        label={t('account.password.confirm')}
        value={confirm}
        onChange={setConfirm}
        error={errors.confirm}
      />
      <Button type="submit" className="w-full" disabled={pending}>
        {pending ? t(`account.${purpose}.submitting`) : t(`account.${purpose}.submit`)}
      </Button>
    </form>
  )
}
