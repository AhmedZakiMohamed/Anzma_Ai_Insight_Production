import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

const ANY = '__any__'

interface Props<V extends string> {
  label: string
  value: V | undefined
  options: { value: V; label: string }[]
  onChange: (v: V | undefined) => void
  /** Adds the "Any" option (default). Turn off for filters that always have a value. */
  allowAny?: boolean
  disabled?: boolean
}

/** Single-choice filter with an "Any" option. */
export function FilterSelect<V extends string>({ label, value, options, onChange, allowAny = true, disabled }: Props<V>) {
  return (
    <Select disabled={disabled} value={value ?? ANY} onValueChange={(v) => onChange(v === ANY ? undefined : (v as V))}>
      <SelectTrigger
        size="sm"
        aria-label={label}
        className={cn('min-w-36', value !== undefined && allowAny && 'border-primary ring-1 ring-inset ring-primary')}
      >
        <span className="text-muted">{label}:</span>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {allowAny && <SelectItem value={ANY}>{t('filter.any')}</SelectItem>}
        {options.map((o) => (
          <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
