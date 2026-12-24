import { CircleCheck, Info, TriangleAlert } from 'lucide-react'
import { groundingIndicator } from '@/api/chatHistory'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

/** Grounding result of an answer: icon plus text, never color alone. General answers get a neutral note; clarifications get none. */
export function GroundingNote({ passed, mode = null }: { passed: boolean; mode?: string | null }) {
  const kind = groundingIndicator(mode, passed)
  if (kind === 'none') return null
  const Icon = kind === 'passed' ? CircleCheck : kind === 'general' ? Info : TriangleAlert
  const key = kind === 'passed' ? 'chat.grounding.passed' : kind === 'general' ? 'chat.grounding.general' : 'chat.grounding.failed'
  return (
    <p className={cn('flex items-start gap-1.5 text-sm', kind === 'passed' ? 'text-ok' : kind === 'general' ? 'text-muted' : 'text-warning')}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      {t(key)}
    </p>
  )
}
