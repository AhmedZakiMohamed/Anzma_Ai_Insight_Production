import { CircleCheck, TriangleAlert } from 'lucide-react'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

/** Grounding result of an answer: icon plus text, never color alone. */
export function GroundingNote({ passed }: { passed: boolean }) {
  const Icon = passed ? CircleCheck : TriangleAlert
  return (
    <p className={cn('flex items-start gap-1.5 text-sm', passed ? 'text-ok' : 'text-warning')}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      {t(passed ? 'chat.grounding.passed' : 'chat.grounding.failed')}
    </p>
  )
}
