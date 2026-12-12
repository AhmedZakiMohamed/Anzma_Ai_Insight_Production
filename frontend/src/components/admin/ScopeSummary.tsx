import { Globe, ShieldOff } from 'lucide-react'
import type { Scope } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'
import { scopeKind, scopeLabel } from './scopeText'

/** Compact scope state: "No data access" (warning), "All buildings, all systems", or the first pairs plus a count. */
export function ScopeSummary({ scopes, max = 1 }: { scopes: Scope[]; max?: number }) {
  const kind = scopeKind(scopes)
  if (kind === 'none')
    return (
      <span className="inline-flex items-center gap-1 text-warning">
        <ShieldOff className="size-3.5" aria-hidden />
        {t('scope.none')}
      </span>
    )
  if (kind === 'all')
    return (
      <span className="inline-flex items-center gap-1">
        <Globe className="size-3.5 text-muted" aria-hidden />
        {t('scope.all')}
      </span>
    )
  const rest = scopes.slice(max)
  return (
    <span className="inline-flex items-center gap-1.5">
      <span>{scopes.slice(0, max).map((s) => scopeLabel(s)).join('; ')}</span>
      {rest.length > 0 && <span className="text-xs text-muted" title={rest.map((s) => scopeLabel(s)).join('; ')}>{tf('scope.more', { n: rest.length })}</span>}
    </span>
  )
}
