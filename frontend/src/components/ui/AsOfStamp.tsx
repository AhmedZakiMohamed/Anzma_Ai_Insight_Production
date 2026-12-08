import { Clock } from 'lucide-react'
import { formatAsOf } from '@/lib/format'
import { tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'

/** "As of" stamp from `window.to` (latest stored record, not the wall clock). */
export function AsOfStamp({ iso, className }: { iso: string; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1 whitespace-nowrap text-xs text-muted', className)}>
      <Clock className="size-3" aria-hidden />
      <time dateTime={iso} dir="ltr">{tf('asOf.label', { time: formatAsOf(iso) })}</time>
    </span>
  )
}
