import { ShieldCheck } from 'lucide-react'
import { tf } from '@/lib/i18n'

export function RoleChip({ name }: { name: string }) {
  return (
    <span className="inline-flex h-5 max-w-40 items-center gap-1 rounded-sm border border-border bg-surface-2 px-1.5 text-xs text-text">
      <ShieldCheck className="size-3 shrink-0 text-muted" aria-hidden />
      <span className="truncate">{name}</span>
    </span>
  )
}

/** A row of role chips; the rest collapse into "+n" with the names in its title. */
export function RoleChips({ names, max = 2 }: { names: string[]; max?: number }) {
  const rest = names.slice(max)
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {names.slice(0, max).map((n) => <RoleChip key={n} name={n} />)}
      {rest.length > 0 && <span className="text-xs text-muted" title={rest.join(', ')}>{tf('role.chip.more', { n: rest.length })}</span>}
    </span>
  )
}
