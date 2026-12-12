import type { ReactNode } from 'react'

export const FIELDS = 'grid grid-cols-[9rem_1fr] gap-x-4 gap-y-1.5 text-sm tabular-nums'

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}
