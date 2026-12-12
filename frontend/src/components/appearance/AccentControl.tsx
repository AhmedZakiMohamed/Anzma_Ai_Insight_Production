import { useId, useState } from 'react'
import { RadioChip } from './RadioChip'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { normalizeHex } from '@/lib/appearance/color'
import { resemblesStatus, type Accent } from '@/lib/appearance/generate'
import { PRESETS } from '@/lib/appearance/presets'
import { t, tf, type MessageKey } from '@/lib/i18n'

export function AccentControl({ accent, onChange }: { accent: Accent; onChange: (a: Accent, said: string) => void }) {
  const id = useId()
  const [draft, setDraft] = useState(accent.kind === 'custom' ? accent.hex : '')
  const typed = draft.trim()
  const hex = normalizeHex(typed)
  const invalid = typed !== '' && !hex
  const note = invalid ? t('appearance.custom.invalid') : hex && resemblesStatus(hex) ? t('appearance.custom.status') : t('appearance.custom.hint')

  const onType = (value: string) => {
    setDraft(value)
    const h = normalizeHex(value)
    if (h) onChange({ kind: 'custom', hex: h }, tf('appearance.done.custom', { hex: h }))
  }

  return (
    <div className="space-y-3">
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">{t('appearance.accent')}</legend>
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((p) => {
            const name = t(`appearance.accent.${p.id}` as MessageKey)
            return (
              <RadioChip key={p.id} name="appearance-accent" swatch={p.hex} checked={accent.kind === 'preset' && accent.id === p.id}
                onChange={() => { setDraft(''); onChange({ kind: 'preset', id: p.id }, tf('appearance.done.accent', { name })) }}>
                {name}
              </RadioChip>
            )
          })}
        </div>
      </fieldset>
      <div className="space-y-1.5">
        <Label htmlFor={id}>{t('appearance.custom')}</Label>
        <div className="flex items-center gap-2">
          <Input id={id} dir="ltr" value={draft} onChange={(e) => onType(e.target.value)} placeholder={PRESETS[0].hex} maxLength={7} spellCheck={false} autoComplete="off"
            aria-invalid={invalid} aria-describedby={`${id}-note`} className="max-w-40" />
          {hex && <span role="img" aria-label={t('appearance.custom.preview')} className="size-6 shrink-0 rounded-sm border border-border-strong" style={{ background: hex }} />}
        </div>
        <p id={`${id}-note`} className={invalid ? 'text-xs text-critical' : 'text-xs text-muted'}>{note}</p>
      </div>
    </div>
  )
}
