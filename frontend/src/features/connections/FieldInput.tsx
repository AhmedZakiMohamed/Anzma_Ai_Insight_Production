import { useId } from 'react'
import type { ProfileField } from '@/api/models/bmsConnections'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { t, tDynamic } from '@/lib/i18n'
import type { Reason, Values } from './connectionLogic'

/** One profile field. Labels and help come from the server catalogue (the single source of what each connector needs). */
export function FieldInput({ field, value, onChange, error, serverError, savedSecret }: {
  field: ProfileField
  value: Values[string] | undefined
  onChange: (v: string | number | boolean) => void
  error?: Reason
  serverError?: string
  savedSecret?: boolean
}) {
  const id = useId()
  const message = error ? tDynamic(`conn.reason.${error}`, 'conn.reason.server') : serverError
  const describe = [field.help ? `${id}-h` : '', message ? `${id}-e` : ''].filter(Boolean).join(' ') || undefined
  if (field.kind === 'boolean') {
    return (
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-3">
          <Label htmlFor={id} className="text-sm">{field.label}</Label>
          <Switch id={id} checked={value === true || (value === undefined && field.default === true)} onCheckedChange={onChange} aria-describedby={describe} />
        </div>
        {field.help && <p id={`${id}-h`} className="text-xs text-muted">{field.help}</p>}
        {message && <p id={`${id}-e`} role="alert" className="text-xs text-critical">{message}</p>}
      </div>
    )
  }
  const secret = field.secret
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{field.label}{field.required && !(secret && savedSecret) && <span className="text-critical" aria-hidden> *</span>}</Label>
      <Input
        id={id}
        type={field.kind === 'password' ? 'password' : 'text'}
        inputMode={field.kind === 'number' ? 'decimal' : undefined}
        value={value === undefined ? '' : String(value)}
        placeholder={secret && savedSecret ? t('conn.secret.saved') : field.placeholder}
        autoComplete={secret ? 'new-password' : 'off'}
        autoCapitalize="off" autoCorrect="off" spellCheck={false}
        dir={field.kind === 'number' || field.name === 'host' ? 'ltr' : undefined}
        aria-invalid={message ? true : undefined}
        aria-required={field.required || undefined}
        aria-describedby={describe}
        onChange={(e) => onChange(e.target.value)}
      />
      {field.help && <p id={`${id}-h`} className="text-xs text-muted">{field.help}</p>}
      {message && <p id={`${id}-e`} role="alert" className="text-xs text-critical">{message}</p>}
    </div>
  )
}
