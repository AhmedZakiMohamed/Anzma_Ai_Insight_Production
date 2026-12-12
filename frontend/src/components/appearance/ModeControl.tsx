import { RadioChip } from './RadioChip'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { useTheme, type ThemeMode } from '@/lib/theme'

const MODES: ThemeMode[] = ['light', 'dark', 'system']

/** Same state as the top-bar ThemeToggle (lib/theme.ts); no copy of it here. */
export function ModeControl({ announce }: { announce: (text: string) => void }) {
  const { mode, setTheme } = useTheme()
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">{t('appearance.mode')}</legend>
      <div className="flex flex-wrap gap-2">
        {MODES.map((m) => (
          <RadioChip key={m} name="appearance-mode" checked={mode === m} onChange={() => { setTheme(m); announce(tf('appearance.done.mode', { name: t(`appearance.mode.${m}` as MessageKey) })) }}>
            {t(`appearance.mode.${m}` as MessageKey)}
          </RadioChip>
        ))}
      </div>
    </fieldset>
  )
}
