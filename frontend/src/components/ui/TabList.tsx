import { useRef, type KeyboardEvent } from 'react'
import { cn } from '@/lib/utils'

export interface TabDef<V extends string> { value: V; label: string }

export const tabId = (value: string) => `tab-${value}`
export const panelId = (value: string) => `tabpanel-${value}`

/** Accessible tabs (automatic activation): arrow keys, Home and End move and select; only the active tab is in the tab order. */
export function TabList<V extends string>({ label, tabs, value, onChange }: {
  label: string
  tabs: TabDef<V>[]
  value: V
  onChange: (v: V) => void
}) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({})

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = tabs.findIndex((x) => x.value === value)
    const rtl = getComputedStyle(e.currentTarget).direction === 'rtl'
    const step = (d: number) => (i + d + tabs.length) % tabs.length
    const next =
      e.key === 'ArrowRight' ? step(rtl ? -1 : 1)
      : e.key === 'ArrowLeft' ? step(rtl ? 1 : -1)
      : e.key === 'Home' ? 0
      : e.key === 'End' ? tabs.length - 1
      : -1
    if (next < 0) return
    e.preventDefault()
    onChange(tabs[next].value)
    refs.current[tabs[next].value]?.focus()
  }

  return (
    <div role="tablist" aria-label={label} onKeyDown={onKeyDown} className="flex gap-1 border-b border-border">
      {tabs.map((tab) => {
        const on = tab.value === value
        return (
          <button
            key={tab.value}
            ref={(el) => { refs.current[tab.value] = el }}
            type="button"
            role="tab"
            id={tabId(tab.value)}
            aria-selected={on}
            aria-controls={panelId(tab.value)}
            tabIndex={on ? 0 : -1}
            onClick={() => onChange(tab.value)}
            className={cn(
              '-mb-px h-9 border-b-2 px-3 text-sm focus-visible:outline-offset-2',
              on ? 'border-primary font-medium text-text' : 'border-transparent text-muted hover:text-text',
            )}
          >
            {tab.label}
          </button>
        )
      })}
    </div>
  )
}
