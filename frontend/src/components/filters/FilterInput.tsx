import { useId, useState } from 'react'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

/**
 * Labelled filter field for the filter bar. Text commits on blur or Enter (so the URL and the query do not change per keystroke);
 * date commits on change. Follows the URL value when it changes elsewhere (Clear filters, a deep link).
 */
export function FilterInput({ label, value, onCommit, type = 'text', min, max, invalid, className, describedBy }: {
  label: string
  value: string
  onCommit: (v: string) => void
  type?: 'text' | 'date'
  min?: string
  max?: string
  invalid?: boolean
  className?: string
  describedBy?: string
}) {
  const id = useId()
  const [text, setText] = useState(value)
  const [seen, setSeen] = useState(value)
  if (seen !== value) {
    setSeen(value)
    setText(value)
  }
  const commit = (v: string) => { if (v.trim() !== value) onCommit(v.trim()) }
  return (
    <div className={cn('flex h-8 items-center gap-1.5 rounded-md border bg-surface ps-2.5 text-sm', invalid ? 'border-critical' : value ? 'border-primary ring-1 ring-inset ring-primary' : 'border-input')}>
      <label htmlFor={id} className="whitespace-nowrap text-muted">{label}:</label>
      <Input
        id={id}
        type={type}
        value={text}
        min={min}
        max={max}
        dir={type === 'date' ? 'ltr' : undefined}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        onChange={(e) => { setText(e.target.value); if (type === 'date') commit(e.target.value) }}
        onBlur={() => commit(text)}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(text) }}
        className={cn('h-7 border-0 bg-transparent px-1.5 text-sm shadow-none', type === 'date' ? 'w-36' : 'w-28', className)}
      />
    </div>
  )
}
