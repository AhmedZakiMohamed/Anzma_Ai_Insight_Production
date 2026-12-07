import { useEffect, useState } from 'react'
import { ArrowUp } from 'lucide-react'
import { formatNumber } from '@/lib/format'
import { tf } from '@/lib/i18n'

const ANNOUNCE_DELAY_MS = 1000

/**
 * Live alerts that could not be merged into the visible page (e.g. you are on page 2) wait here;
 * a click goes to the latest. The status region is always mounted so changes are announced, and
 * the text is debounced so a burst of arrivals is read once, not once per alert.
 */
export function NewAlertsBar({ count, onRefresh }: { count: number; onRefresh: () => void }) {
  const text = count > 0 ? tf(count === 1 ? 'alerts.new.one' : 'alerts.new.other', { n: formatNumber(count) }) : ''
  const [announced, setAnnounced] = useState('')
  useEffect(() => {
    const id = setTimeout(() => setAnnounced(text), text ? ANNOUNCE_DELAY_MS : 0)
    return () => clearTimeout(id)
  }, [text])

  return (
    <>
      <div role="status" aria-atomic="true" className="sr-only">{announced}</div>
      {count > 0 && (
        // Zero-height sticky anchor: the button floats over the rows below the 36px (h-9) header, so nothing shifts.
        <div className="pointer-events-none sticky top-0 z-20 flex h-0 justify-center">
          <button
            type="button"
            onClick={onRefresh}
            className="pointer-events-auto relative top-11 flex items-center gap-2 rounded-md border border-primary bg-surface px-3 py-1.5 text-sm font-medium text-primary shadow-overlay hover:bg-surface-2"
          >
            <ArrowUp className="size-4" aria-hidden />
            {text}
          </button>
        </div>
      )}
    </>
  )
}
