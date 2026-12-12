import { Palette } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { AccentControl } from './AccentControl'
import { BrightnessControl } from './BrightnessControl'
import { ModeControl } from './ModeControl'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { resetAppearance, setAccent, setLevel, useAppearance, type AppearanceSnapshot } from '@/lib/appearance/store'
import { t } from '@/lib/i18n'

const NBSP = ' '

/** Appearance button + sheet. Device-only preference: independent of the layout Save/Cancel and its unsaved-changes guard. */
export function AppearancePanel() {
  const { appearance, adjusted, persisted } = useAppearance()
  const [said, setSaid] = useState('')
  // Radix returns focus to the trigger when the sheet closes.
  const announce = (text: string, snap?: AppearanceSnapshot) => {
    const full = snap?.adjusted ? `${text} ${t('appearance.adjusted')}` : text
    setSaid((p) => (p === full ? full + NBSP : full)) // an identical message would not be re-announced
  }
  const reset = () => {
    resetAppearance()
    toast(t('appearance.reset'))
    announce(t('appearance.reset'))
  }

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="outline" size="sm"><Palette aria-hidden />{t('appearance.open')}</Button>
      </SheetTrigger>
      <SheetContent>
        <SheetHeader>
          <SheetTitle>{t('appearance.title')}</SheetTitle>
          <SheetDescription>{t('appearance.description')}</SheetDescription>
        </SheetHeader>
        <div className="flex-1 space-y-6 overflow-y-auto px-4">
          <ModeControl announce={announce} />
          <AccentControl accent={appearance.accent} onChange={(a, text) => announce(text, setAccent(a))} />
          <BrightnessControl level={appearance.level} onChange={(l, text) => announce(text, setLevel(l))} />
          <div className="space-y-2">
            <Button variant="outline" size="sm" onClick={reset}>{t('appearance.reset')}</Button>
            <p className="text-xs text-muted">{t('appearance.reset.note')}</p>
          </div>
        </div>
        <div className="space-y-1 border-t border-border p-4 text-sm">
          {adjusted && <p className="text-muted">{t('appearance.adjusted')}</p>}
          <p className={persisted ? 'text-muted' : 'text-critical'}>{persisted ? t('appearance.saved') : t('appearance.notSaved')}</p>
        </div>
        <p role="status" aria-live="polite" className="sr-only">{said}</p>
      </SheetContent>
    </Sheet>
  )
}
