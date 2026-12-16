import { Eye, EyeOff } from 'lucide-react'
import { useState, type ReactNode, type Ref } from 'react'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t } from '@/lib/i18n'

/** New-password input with a show/hide toggle. The error renders under the field and is announced (role="alert"). */
export function PasswordField({ id, label, labelEnd, value, onChange, error, hint, inputRef, autoComplete = 'new-password' }: {
  id: string
  label: string
  /** Optional control at the end of the label row (e.g. a "Forgot password?" link). */
  labelEnd?: ReactNode
  value: string
  onChange: (v: string) => void
  error?: string
  hint?: string
  inputRef?: Ref<HTMLInputElement>
  autoComplete?: 'new-password' | 'current-password'
}) {
  const [shown, setShown] = useState(false)
  const note = error ? `${id}-error` : hint ? `${id}-hint` : undefined
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <Label htmlFor={id}>{label}</Label>
        {labelEnd}
      </div>
      <div className="relative">
        <Input
          id={id}
          ref={inputRef}
          type={shown ? 'text' : 'password'}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck={false}
          required
          dir="ltr"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={note}
          className="pe-10"
        />
        <button
          type="button"
          onClick={() => setShown((s) => !s)}
          aria-pressed={shown}
          aria-label={shown ? t('account.password.hide') : t('account.password.show')}
          className="absolute inset-y-0 end-0 grid w-9 place-items-center rounded-md text-muted hover:text-text focus-visible:outline-offset-2"
        >
          {shown ? <EyeOff className="size-4" aria-hidden /> : <Eye className="size-4" aria-hidden />}
        </button>
      </div>
      {error ? (
        <p id={note} role="alert" className="text-sm text-critical">{error}</p>
      ) : hint ? (
        <p id={note} className="text-sm text-muted">{hint}</p>
      ) : null}
    </div>
  )
}
