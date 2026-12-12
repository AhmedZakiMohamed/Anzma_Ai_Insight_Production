import { useEffect, useId, useRef, useState, type ComponentProps, type KeyboardEvent, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { locale } from '@/lib/i18n'
import { cn } from '@/lib/utils'

/** Toolbar with one tab stop: arrow keys, Home and End move between its buttons (roving tabindex). */
export function WidgetToolbar({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [active, setActive] = useState(0)
  const items = () => Array.from(ref.current?.querySelectorAll<HTMLElement>('[data-tool]') ?? [])

  useEffect(() => { items().forEach((el, i) => { el.tabIndex = i === active ? 0 : -1 }) })

  const onKeyDown = (e: KeyboardEvent) => {
    const list = items()
    const i = list.indexOf(document.activeElement as HTMLElement)
    if (i < 0) return
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? list.length - 1
      : e.key === 'ArrowRight' ? i + (locale.dir === 'rtl' ? -1 : 1)
      : e.key === 'ArrowLeft' ? i + (locale.dir === 'rtl' ? 1 : -1) : null
    if (next === null || next < 0 || next >= list.length) return
    e.preventDefault()
    list[next].focus()
  }
  const onFocus = (e: React.FocusEvent) => {
    const i = items().indexOf(e.target as HTMLElement)
    if (i >= 0) setActive(i)
  }

  return (
    <div ref={ref} role="toolbar" aria-label={label} onKeyDown={onKeyDown} onFocus={onFocus} className={cn('flex flex-wrap items-center gap-x-3 gap-y-1', className)}>
      {children}
    </div>
  )
}

/** Visually grouped set of toolbar buttons. With `legend` the label is shown as text next to the group. */
export function ToolGroup({ label, legend, children }: { label: string; legend?: boolean; children: ReactNode }) {
  const id = useId()
  return (
    <div role="group" {...(legend ? { 'aria-labelledby': id } : { 'aria-label': label })} className="flex items-center gap-0.5">
      {legend && <span id={id} className="me-1 text-xs text-muted">{label}</span>}
      {children}
    </div>
  )
}

/** Icon button for a toolbar with a visible tooltip. `action` is the stable id used to put focus back after a change. */
export function ToolButton({ label, action, className, ...props }: { label: string; action: string } & Omit<ComponentProps<typeof Button>, 'aria-label'>) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={label}
          data-tool=""
          data-action={action}
          className={cn('size-7', className)}
          {...props}
        />
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}
