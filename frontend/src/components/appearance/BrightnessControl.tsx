import { useId } from 'react'
import { Label } from '@/components/ui/label'
import { LEVELS, type Level } from '@/lib/appearance/generate'
import { t, tf, type MessageKey } from '@/lib/i18n'

const levelName = (l: Level) => t(`appearance.level.${l}` as MessageKey)

/** 5-step native range, darker to lighter. Ticks are decoration; the value text is announced by the input itself. */
export function BrightnessControl({ level, onChange }: { level: Level; onChange: (l: Level, said: string) => void }) {
  const id = useId()
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{t('appearance.brightness')}: <span className="font-normal text-muted">{levelName(level)}</span></Label>
      <input id={id} type="range" min={-2} max={2} step={1} value={level} aria-valuetext={levelName(level)}
        onChange={(e) => { const l = Number(e.target.value) as Level; onChange(l, tf('appearance.done.level', { name: levelName(l) })) }}
        className="w-full accent-primary" />
      <div aria-hidden className="flex justify-between px-1.5">
        {LEVELS.map((l) => <span key={l} className="h-1.5 w-px bg-border-strong" />)}
      </div>
      <div className="flex justify-between text-xs text-muted">
        <span>{t('appearance.brightness.darker')}</span>
        <span>{t('appearance.brightness.lighter')}</span>
      </div>
    </div>
  )
}
