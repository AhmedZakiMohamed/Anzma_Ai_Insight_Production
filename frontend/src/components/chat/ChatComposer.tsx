import { Send, Square } from 'lucide-react'
import { forwardRef, useId, type KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

interface Props {
  value: string
  onChange: (v: string) => void
  onSend: () => void
  onCancel: () => void
  pending: boolean
  /** Why input and Send are disabled (missing permission); undefined when allowed. */
  denied?: string
}

/** Multiline composer. Enter sends, Shift+Enter adds a line; no send while pending or without permission. Cancel replaces Send while pending. */
export const ChatComposer = forwardRef<HTMLTextAreaElement, Props>(function ChatComposer({ value, onChange, onSend, onCancel, pending, denied }, ref) {
  const hintId = useId()
  const canSend = value.trim().length >= 2 && !pending && !denied
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
    e.preventDefault()
    if (canSend) onSend()
  }
  return (
    <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (canSend) onSend() }}>
      <div className="min-w-0 flex-1">
        <textarea
          ref={ref}
          rows={2}
          maxLength={1000}
          value={value}
          disabled={!!denied}
          title={denied}
          dir="auto"
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-label={t('chat.composer.label')}
          aria-describedby={hintId}
          placeholder={t('chat.composer.placeholder')}
          className="block max-h-40 min-h-[3.25rem] w-full resize-y rounded-md border border-border-strong bg-surface px-3 py-2 text-sm placeholder:text-muted disabled:cursor-not-allowed disabled:opacity-60"
        />
        <p id={hintId} className="mt-1 text-xs text-muted">{denied ?? t('chat.composer.hint')}</p>
      </div>
      {pending ? (
        <Button type="button" variant="outline" onClick={onCancel} className="mb-6 h-[3.25rem]">
          <Square aria-hidden />
          {t('chat.cancel')}
        </Button>
      ) : (
        <span title={denied ? t('chat.send.noPermission') : undefined} className="mb-6 inline-flex">
          <Button type="submit" disabled={!canSend} aria-disabled={!canSend} className="h-[3.25rem]">
            <Send className="rtl:-scale-x-100" aria-hidden />
            {t('chat.composer.send')}
          </Button>
        </span>
      )}
    </form>
  )
})
