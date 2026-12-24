import { Loader2, RotateCcw, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { chatErrorMessage, isAbort } from '@/api/chatErrors'
import { buildChatHistory } from '@/api/chatHistory'
import { isForbidden } from '@/api/errors'
import { useChatQuestions, useSendChat } from '@/api/hooks/useChat'
import { usePermissions } from '@/api/hooks/usePermissions'
import type { ChatSessionState } from '@/api/normalize'
import { EmptyState } from '@/components/states'
import { StateMessage } from '@/components/states/StateMessage'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { ChatComposer } from './ChatComposer'
import { ChatMessage, type ChatTurn } from './ChatMessage'
import { SuggestedQuestions } from './SuggestedQuestions'

const SLOW_HINT_MS = 8000

/**
 * The whole assistant conversation: transcript, suggestions and composer. Fills its container, so the /chat page and a side
 * Sheet can both host it. `building` (code) and `hours` come from the global filters; no system filter exists on POST /chat.
 * The conversation lives in this component only (memory; nothing is stored). Needs chat.use: without it nothing is requested.
 */
export function ChatPanel({ building, hours, className }: { building?: string; hours?: number; className?: string }) {
  const { can, isPending: permPending } = usePermissions()
  const allowed = !permPending && can('chat.use')
  const questions = useChatQuestions(allowed)
  const send = useSendChat()
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [draft, setDraft] = useState('')
  const [failed, setFailed] = useState<{ text: string; error: unknown } | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const [slow, setSlow] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  // Opaque: stored exactly as the last reply returned it (object, null or absent) and sent back unchanged with the next message.
  const [sessionState, setSessionState] = useState<ChatSessionState>()
  const nextId = useRef(1)
  const composer = useRef<HTMLTextAreaElement>(null)
  const end = useRef<HTMLDivElement>(null)
  const controller = useRef<AbortController | null>(null)
  const inFlight = useRef(false) // set synchronously: two Enter presses in one frame cannot both pass
  const pending = send.isPending

  // 403 on the suggestions means the server refuses this account: treat it as no permission too.
  const denied = !allowed && !permPending ? t('chat.noPermission') : isForbidden(questions.error) ? t('chat.noPermission') : undefined

  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [turns.length, pending, failed, cancelled])
  useEffect(() => () => controller.current?.abort(), []) // leaving the page cancels a running request
  useEffect(() => {
    if (!pending) return
    const id = setTimeout(() => setSlow(true), SLOW_HINT_MS)
    return () => { clearTimeout(id); setSlow(false) }
  }, [pending])

  const submit = (text: string, operatorTurnId: number | null) => {
    if (inFlight.current || denied) return
    inFlight.current = true
    const ac = new AbortController()
    controller.current = ac
    setFailed(null)
    setCancelled(false)
    setAnnouncement('')
    send.mutate(
      { send: { message: text, building, hours, sessionState, history: buildChatHistory(turns) }, signal: ac.signal },
      {
        onSuccess: ({ reply, isMock }) => {
          setTurns((ts) => [...ts, { id: nextId.current++, role: 'assistant', reply, isMock }])
          setSessionState(reply.sessionState) // as returned; never merged or edited
          setAnnouncement(tf('chat.sr.reply', { answer: reply.answer }))
        },
        onError: (error) => {
          if (isAbort(error)) {
            // Cancelled: no answer exists. Take the question back out of the transcript and into the composer.
            if (operatorTurnId !== null) setTurns((ts) => ts.filter((x) => x.id !== operatorTurnId))
            setDraft((d) => (d.trim() === '' ? text : d))
            setCancelled(true)
            setAnnouncement(t('chat.cancelled'))
          } else {
            setFailed({ text, error })
          }
        },
        onSettled: () => {
          inFlight.current = false
          if (controller.current === ac) controller.current = null
          composer.current?.focus()
        },
      },
    )
  }
  const onSend = () => {
    const text = draft.trim()
    if (!text || inFlight.current) return
    setDraft('')
    const id = nextId.current++
    setTurns((ts) => [...ts, { id, role: 'operator', text }])
    submit(text, id)
  }
  const onCancel = () => controller.current?.abort()
  const reset = () => {
    controller.current?.abort()
    setTurns([]); setSessionState(undefined); setFailed(null); setCancelled(false); setDraft('')
    composer.current?.focus()
  }
  const pick = (q: string) => { setDraft(q); composer.current?.focus() }

  const suggestions = (stacked: boolean) => (
    <SuggestedQuestions
      stacked={stacked}
      questions={questions.data?.questions ?? []}
      extra={questions.data?.extra ?? []}
      loading={allowed && questions.isPending}
      error={questions.error}
      disabled={!!denied}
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
            {denied
              ? <p role="alert" className="mx-auto max-w-md text-sm text-warning">{denied}</p>
              : <div className="mx-auto max-w-md">{suggestions(true)}</div>}
          </div>
        ) : (
          <ol aria-label={t('chat.transcript.label')} className="mx-auto max-w-3xl space-y-4">
            {turns.map((turn) => <ChatMessage key={turn.id} turn={turn} />)}
          </ol>
        )}
        <div className="mx-auto max-w-3xl">
          {pending && (
            <div role="status" className="mt-4 space-y-1 text-sm text-muted">
              <p className="flex items-center gap-2">
                <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
                {t('chat.pending')}
              </p>
              {slow && <p className="text-xs">{t('chat.stillWaiting')}</p>}
            </div>
          )}
          {cancelled && !pending && <p role="status" className="mt-4 text-sm text-muted">{t('chat.cancelled')}</p>}
          {failed && (
            <div className="mt-4">
              <StateMessage
                icon={TriangleAlert}
                tone="critical"
                role="alert"
                bare
                title={t('chat.error.title')}
                body={chatErrorMessage(failed.error)}
                action={!denied && !pending && (
                  <Button variant="outline" size="sm" onClick={() => submit(failed.text, null)}>{t('chat.error.retry')}</Button>
                )}
              />
            </div>
          )}
        </div>
        <div ref={end} />
      </div>
      <div className="space-y-3 border-t border-border bg-surface p-3">
        {(turns.length > 0 || sessionState !== undefined) && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <details>
              <summary className="cursor-pointer text-sm text-muted focus-visible:outline-offset-2">{t('chat.suggest.title')}</summary>
              <div className="mt-2">{suggestions(false)}</div>
            </details>
            <Button variant="ghost" size="sm" onClick={reset}>
              <RotateCcw aria-hidden />
              {t('chat.new')}
            </Button>
          </div>
        )}
        <ChatComposer ref={composer} value={draft} onChange={setDraft} onSend={onSend} onCancel={onCancel} pending={pending} denied={denied} />
      </div>
    </div>
  )
}
