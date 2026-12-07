import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

interface Props {
  icon: LucideIcon
  title: string
  body?: string
  action?: ReactNode
  tone?: 'neutral' | 'critical'
  role?: 'alert' | 'status'
  /** No border or background, for use inside a panel that already has them. */
  bare?: boolean
}

/** Shared layout for empty, error and forbidden states. */
export function StateMessage({ icon: Icon, title, body, action, tone = 'neutral', role, bare }: Props) {
  return (
    <div
      role={role}
      className={cn(
        'mx-auto flex max-w-md flex-col items-start gap-3',
        bare ? 'py-2' : 'rounded-lg border border-border bg-surface p-6',
      )}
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
