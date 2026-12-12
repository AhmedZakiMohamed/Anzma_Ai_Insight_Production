import type { ReactNode } from 'react'

/** A native radio with a visible text label; the whole chip is the click target. Arrow keys move within the group. */
export function RadioChip({ name, checked, onChange, children, swatch }: {
  name: string
  checked: boolean
  onChange: () => void
  children: ReactNode
  /** Preview color shown next to the label (never the only cue). */
  swatch?: string
}) {
  return (
    <label className="inline-flex h-9 cursor-pointer items-center gap-2 rounded-md border border-border-strong px-3 text-sm has-checked:border-primary has-checked:bg-surface-2 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-primary">
      <input type="radio" name={name} checked={checked} onChange={onChange} className="sr-only" />
      {swatch && <span aria-hidden className="size-4 shrink-0 rounded-sm border border-border-strong" style={{ background: swatch }} />}
      {children}
    </label>
  )
}
