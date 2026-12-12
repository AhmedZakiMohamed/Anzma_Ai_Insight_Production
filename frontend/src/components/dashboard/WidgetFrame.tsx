import { useEffect, useRef, useState, type ReactNode } from 'react'
import { SlidersHorizontal } from 'lucide-react'
import { tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'

export type FrameBody = 'padded' | 'flush' | 'fill'
const BODY: Record<FrameBody, string> = {
  padded: 'overflow-auto p-3',
  /** Tables: edge to edge, the card scrolls. */
  flush: 'overflow-auto',
  /** The widget manages its own height and scrolling (chat). */
  fill: 'overflow-hidden',
}

/** Tracks whether the element can scroll at all, and whether content is still hidden below. */
function useScrollState() {
  const ref = useRef<HTMLDivElement>(null)
  const [more, setMore] = useState(false)
  const [scrollable, setScrollable] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const update = () => {
      setMore(el.scrollHeight - el.scrollTop - el.clientHeight > 4)
      setScrollable(el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1)
    }
    update()
    el.addEventListener('scroll', update, { passive: true })
    const ro = new ResizeObserver(update)
    ro.observe(el)
    if (el.firstElementChild) ro.observe(el.firstElementChild)
    const mo = new MutationObserver(update)
    mo.observe(el, { childList: true, subtree: true })
    return () => { el.removeEventListener('scroll', update); ro.disconnect(); mo.disconnect() }
  }, [])
  return { ref, more, scrollable }
}

/** Card around one dashboard widget: title row, optional "own filters" marker and action, body that scrolls inside the card. */
export function WidgetFrame({ title, overrides, action, body = 'padded', children, className }: {
  title: string
  /** Human-readable list of this widget's own settings (e.g. "Last 6 hours"); shown as a marker when present. */
  overrides?: string
  /** End of the header, e.g. the "View all" link. */
  action?: ReactNode
  body?: FrameBody
  children: ReactNode
  className?: string
}) {
  const { ref, more, scrollable } = useScrollState()
  // A scrollable region must be reachable by keyboard; `fill` bodies manage their own scrolling.
  const focusable = scrollable && body !== 'fill'
  return (
    <section
      aria-label={title}
      className={cn('flex min-h-0 min-w-0 flex-col overflow-hidden rounded-lg border border-border bg-surface', className)}
    >
      <header className="flex items-center justify-between gap-2 border-b border-border px-3 py-2">
        <h2 className="truncate text-base font-semibold">{title}</h2>
        <div className="flex shrink-0 items-center gap-2">
          {overrides && (
            <span
              title={overrides}
              className="inline-flex h-5 items-center gap-1 rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted"
            >
              <SlidersHorizontal className="size-3" aria-hidden />
              <span>{overrides}</span>
            </span>
          )}
          {action}
        </div>
      </header>
      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={ref}
          {...(focusable ? { tabIndex: 0, role: 'region', 'aria-label': tf('widget.scrollRegion', { title }) } : {})}
          className={cn('min-h-0 flex-1', BODY[body], focusable && 'focus-visible:-outline-offset-2')}
        >
          {children}
        </div>
        {more && <div aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 bg-border-strong" />}
      </div>
    </section>
  )
}
