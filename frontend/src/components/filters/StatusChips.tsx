import type { LucideIcon } from 'lucide-react'
import { formatNumber } from '@/lib/format'
import { cn } from '@/lib/utils'

export interface Chip<V extends string> { value: V; label: string; count?: number; icon?: LucideIcon }

/** Single-select chip group with counts. Clicking the active chip clears the selection. */
export function StatusChips<V extends string>({ label, chips, value, onChange }: {
  label: string
  chips: Chip<V>[]
  value: V | undefined
  onChange: (v: V | undefined) => void
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
      {chips.map(({ value: v, label: text, count, icon: Icon }) => {
        const on = value === v
        return (
          <button
            key={v}
            type="button"
            aria-pressed={on}
            disabled={count === 0 && !on}
            onClick={() => onChange(on ? undefined : v)}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm tabular-nums focus-visible:outline-offset-2 disabled:opacity-50',
              on ? 'border-primary bg-primary/15 text-text ring-1 ring-inset ring-primary' : 'border-border bg-surface text-muted hover:bg-surface-2',
            )}
          >
            {Icon && <Icon className="size-3.5" aria-hidden />}
            {text}
            {count !== undefined && <span className="font-medium text-text">{formatNumber(count)}</span>}
          </button>
        )
      })}
    </div>
  )
}
