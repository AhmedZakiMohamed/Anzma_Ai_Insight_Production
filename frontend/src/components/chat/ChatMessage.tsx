import { FlaskConical, TriangleAlert } from 'lucide-react'
import type { ChatReply } from '@/api/normalize'
import { SafeValue } from '@/components/ui/SafeValue'
import { formatNumber } from '@/lib/format'
import { t, tf } from '@/lib/i18n'
import { GroundingNote } from './GroundingNote'
import { SourceList } from './SourceList'

export type ChatTurn =
  | { id: number; role: 'operator'; text: string }
  | { id: number; role: 'assistant'; reply: ChatReply; isMock: boolean }

const Role = ({ label }: { label: string }) => <p className="mb-1 text-xs font-medium text-muted">{label}</p>

function OperatorMessage({ text }: { text: string }) {
  return (
    <li className="rounded-md border border-border bg-surface-2 px-3 py-2">
      <Role label={t('chat.role.operator')} />
      <p className="whitespace-pre-wrap break-words text-sm">{text}</p>
    </li>
  )
}

function AssistantMessage({ reply, isMock }: { reply: ChatReply; isMock: boolean }) {
  const meta = [
    tf('chat.meta.source', { value: reply.source }),
    tf('chat.meta.language', { value: reply.language }),
    ...(reply.count !== null ? [tf('chat.meta.count', { value: formatNumber(reply.count) })] : []),
  ]
  return (
    <li className="space-y-3 border-s-2 border-primary ps-3">
      <div>
        <Role label={t('chat.role.assistant')} />
        {isMock && (
          <p className="mb-2 flex items-start gap-1.5 rounded-sm border border-border-strong bg-surface-2 px-2 py-1 text-xs text-muted">
            <FlaskConical className="mt-0.5 size-3 shrink-0" aria-hidden />
            {t('chat.mock.note')}
          </p>
        )}
        <p className="max-w-prose whitespace-pre-wrap break-words text-sm">{reply.answer}</p>
      </div>
      {!reply.dataSufficient && (
        <p className="flex items-start gap-1.5 text-sm text-warning">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          {t('chat.insufficient')}
        </p>
      )}
      <GroundingNote passed={reply.groundingPassed} />
      <p className="flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-muted">
        {meta.map((m) => <span key={m} dir="auto">{m}</span>)}
      </p>
      {reply.window !== null && reply.window !== undefined && (
        <div className="text-xs">
          <span className="text-muted">{t('chat.meta.window')}: </span>
          <SafeValue value={reply.window} />
        </div>
      )}
      <SourceList sources={reply.sources} />
    </li>
  )
}

export function ChatMessage({ turn }: { turn: ChatTurn }) {
  return turn.role === 'operator'
    ? <OperatorMessage text={turn.text} />
    : <AssistantMessage reply={turn.reply} isMock={turn.isMock} />
}
