import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

interface Props {
  icon: LucideIcon
  title: string
  body?: string
  action?: ReactNode
  tone?: 'neutral' | 'critical'
  role?: 'alert' | 'status'
}

/** Shared layout for empty, error and forbidden states. */
export function StateMessage({ icon: Icon, title, body, action, tone = 'neutral', role }: Props) {
  return (
    <div
      role={role}
      className="mx-auto flex max-w-md flex-col items-start gap-3 rounded-lg border border-border bg-surface p-6"
    >
      <span
        className={
          tone === 'critical'
            ? 'flex size-8 items-center justify-center rounded-sm bg-critical-bg text-critical'
            : 'flex size-8 items-center justify-center rounded-sm bg-surface-2 text-muted'
        }
      >
        <Icon className="size-4" aria-hidden />
      </span>
      <h2 className="text-lg font-semibold">{title}</h2>
      {body && <p className="text-muted">{body}</p>}
      {action}
    </div>
  )
}
