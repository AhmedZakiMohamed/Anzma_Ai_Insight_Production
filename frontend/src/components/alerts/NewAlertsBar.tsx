import { ArrowUp } from 'lucide-react'
import { formatNumber } from '@/lib/format'
import { tf } from '@/lib/i18n'

/** Operators keep their place: new alerts only announce themselves here; a click refreshes the list. */
export function NewAlertsBar({ count, onRefresh }: { count: number; onRefresh: () => void }) {
  if (count === 0) return null
  return (
    <button
      type="button"
      onClick={onRefresh}
      className="flex w-full items-center justify-center gap-2 rounded-md border border-primary bg-surface px-3 py-2 text-sm font-medium text-primary hover:bg-surface-2"
    >
      <ArrowUp className="size-4" aria-hidden />
      {tf(count === 1 ? 'alerts.new.one' : 'alerts.new.other', { n: formatNumber(count) })}
    </button>
  )
}
