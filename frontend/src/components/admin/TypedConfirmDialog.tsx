import { useId, useState } from 'react'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'
import { AdminConfirmDialog } from './AdminConfirmDialog'

/** Confirmation that stays disabled until the typed text equals `expected` (trimmed, case-insensitive, like the server). */
export function TypedConfirmDialog({ expected, onOpenChange, ...rest }: Omit<Parameters<typeof AdminConfirmDialog>[0], 'children' | 'confirmDisabled'> & { expected: string }) {
  const [text, setText] = useState('')
  const id = useId()
  const match = text.trim().toLowerCase() === expected.trim().toLowerCase()
  return (
    <AdminConfirmDialog
      {...rest}
      confirmDisabled={!match}
      onOpenChange={(o) => { if (!o) setText(''); onOpenChange(o) }}
    >
      <div className="space-y-1.5">
        <Label htmlFor={id}>{tf('admin.typed.label', { value: expected })}</Label>
        <Input
          id={id} value={text} onChange={(e) => setText(e.target.value)} dir="ltr" autoComplete="off" spellCheck={false}
          aria-describedby={`${id}-hint`}
        />
        <p id={`${id}-hint`} className="text-xs text-muted">{t('admin.typed.hint')}</p>
      </div>
    </AdminConfirmDialog>
  )
}
