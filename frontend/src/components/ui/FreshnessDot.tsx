import type { FreshnessState } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { freshnessStyle } from './freshnessStyle'

/** Dot + icon + text label: the state never relies on color alone. */
export function FreshnessDot({ state, className }: { state: FreshnessState; className?: string }) {
  const { icon: Icon, dot, text } = freshnessStyle[state]
  return (
    <span className={cn('inline-flex items-center gap-1.5 whitespace-nowrap', className)}>
      <span aria-hidden className={cn('size-2 rounded-full', dot)} />
      <Icon className={cn('size-3.5', text)} aria-hidden />
      {t(`freshness.state.${state}`)}
    </span>
  )
}
