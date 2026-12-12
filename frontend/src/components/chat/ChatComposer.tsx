import { Send } from 'lucide-react'
import { forwardRef, useId, type KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

interface Props {
  value: string
  onChange: (v: string) => void
  onSend: () => void
  pending: boolean
}

/** Multiline composer. Enter sends, Shift+Enter adds a line; sending is blocked while a request is pending. */
export const ChatComposer = forwardRef<HTMLTextAreaElement, Props>(function ChatComposer({ value, onChange, onSend, pending }, ref) {
  const hintId = useId()
  const canSend = value.trim() !== '' && !pending
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
    e.preventDefault()
    if (canSend) onSend()
  }
  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(e) => { e.preventDefault(); if (canSend) onSend() }}
    >
      <div className="min-w-0 flex-1">
        <textarea
          ref={ref}
          rows={2}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-label={t('chat.composer.label')}
          aria-describedby={hintId}
          placeholder={t('chat.composer.placeholder')}
          className="block max-h-40 min-h-[3.25rem] w-full resize-y rounded-md border border-border-strong bg-surface px-3 py-2 text-sm placeholder:text-muted"
        />
        <p id={hintId} className="mt-1 text-xs text-muted">{t('chat.composer.hint')}</p>
      </div>
      <Button type="submit" disabled={!canSend} className="mb-6 h-[3.25rem]">
        <Send className="rtl:-scale-x-100" aria-hidden />
        {t('chat.composer.send')}
      </Button>
    </form>
  )
})
