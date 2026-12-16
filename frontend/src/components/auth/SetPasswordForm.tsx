import { useEffect, useRef, useState, type FormEvent } from 'react'
import { TriangleAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import { PasswordField } from './PasswordField'
import { checkNewPassword, serverPasswordErrors, type PasswordErrors } from './passwordErrors'

export type Purpose = 'reset' | 'accept'

/** New password + confirmation, shared by reset-password and accept-invite. Client checks are a convenience: the server decides. */
export function SetPasswordForm({ purpose, pending, submit }: {
  purpose: Purpose
  pending: boolean
  /** Resolves through the callbacks; `onError` gets the raw error. */
  submit: (password: string, cb: { onError: (e: unknown) => void }) => void
}) {
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [errors, setErrors] = useState<PasswordErrors>({})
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
    const next = checkNewPassword(password, confirm)
    setErrors(next)
    if (next.password || next.confirm) return
    // The fields are cleared after every attempt: a password is never kept in the form once it has been sent.
    submit(password, { onError: (err) => setErrors(serverPasswordErrors(err, t('account.error.generic'))) })
    setPassword('')
    setConfirm('')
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
