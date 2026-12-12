import { Loader2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useChatQuestions, useSendChat } from '@/api/hooks/useChat'
import { isForbidden } from '@/api/errors'
import { EmptyState, ErrorState, ForbiddenState } from '@/components/states'
import { t, tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { ChatComposer } from './ChatComposer'
import { ChatMessage, type ChatTurn } from './ChatMessage'
import { SuggestedQuestions } from './SuggestedQuestions'

/**
 * The whole assistant conversation: transcript, suggestions and composer. Fills its container, so the /chat page and a side
 * Sheet can both host it. `building` (code) and `hours` come from the global filters; no system filter exists on POST /chat.
 * The conversation lives in this component only (no history endpoint is documented).
 */
export function ChatPanel({ building, hours, className }: { building?: string; hours?: number; className?: string }) {
  const questions = useChatQuestions()
  const send = useSendChat()
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [draft, setDraft] = useState('')
  const [failed, setFailed] = useState<{ text: string; error: Error } | null>(null)
  const [announcement, setAnnouncement] = useState('')
  // Opaque: stored exactly as the last reply returned it and sent back with the next message.
  const [sessionState, setSessionState] = useState<Record<string, unknown> | undefined>()
  const nextId = useRef(1)
  const composer = useRef<HTMLTextAreaElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const pending = send.isPending

  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [turns.length, pending, failed])

  const submit = (text: string, addTurn: boolean) => {
    if (pending) return
    if (addTurn) setTurns((ts) => [...ts, { id: nextId.current++, role: 'operator', text }])
    setFailed(null)
    setAnnouncement('')
    send.mutate(
      { message: text, building, hours, sessionState },
      {
        onSuccess: ({ reply, isMock }) => {
          setTurns((ts) => [...ts, { id: nextId.current++, role: 'assistant', reply, isMock }])
          setSessionState(reply.sessionState)
          setAnnouncement(tf('chat.sr.reply', { answer: reply.answer }))
        },
        onError: (error) => setFailed({ text, error }),
      },
    )
  }
  const onSend = () => {
    const text = draft.trim()
    if (!text) return
    setDraft('')
    submit(text, true)
  }
  const pick = (q: string) => { setDraft(q); composer.current?.focus() }

  const suggestions = (stacked: boolean) => (
    <SuggestedQuestions
      stacked={stacked}
      questions={questions.data?.questions ?? []}
      extra={questions.data?.extra ?? []}
      loading={questions.isPending}
      error={questions.error}
      onRetry={() => void questions.refetch()}
      onPick={pick}
    />
  )

  return (
    <div className={cn('flex h-full min-h-0 flex-col', className)}>
      <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
      <div className="min-h-0 flex-1 overflow-y-auto p-4" tabIndex={0} role="region" aria-label={t('chat.transcript.label')}>
        {turns.length === 0 && !pending && !failed ? (
          <div className="max-w-xl space-y-4">
            <EmptyState bare title={t('chat.empty.title')} body={t('chat.empty.body')} />
            <div className="mx-auto max-w-md">{suggestions(true)}</div>
          </div>
        ) : (
          <ol aria-label={t('chat.transcript.label')} className="mx-auto max-w-3xl space-y-4">
            {turns.map((turn) => <ChatMessage key={turn.id} turn={turn} />)}
          </ol>
        )}
        <div className="mx-auto max-w-3xl">
          {pending && (
            <p role="status" className="mt-4 flex items-center gap-2 text-sm text-muted">
              <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
              {t('chat.pending')}
            </p>
          )}
          {failed && (
            <div className="mt-4">
              {isForbidden(failed.error)
                ? <ForbiddenState bare message={failed.error.message} />
                : <ErrorState bare error={failed.error} onRetry={() => submit(failed.text, false)} />}
            </div>
          )}
        </div>
        <div ref={end} />
      </div>
      <div className="space-y-3 border-t border-border bg-surface p-3">
        {turns.length > 0 && (
          <details>
            <summary className="cursor-pointer text-sm text-muted focus-visible:outline-offset-2">{t('chat.suggest.title')}</summary>
            <div className="mt-2">{suggestions(false)}</div>
          </details>
        )}
        <ChatComposer ref={composer} value={draft} onChange={setDraft} onSend={onSend} pending={pending} />
      </div>
    </div>
  )
}
