import { User, Users } from 'lucide-react'
import type { LayoutSource } from '@/api/normalize'
import { t } from '@/lib/i18n'

/** Where the layout on screen comes from: the user's own or the role default. Icon plus text, never color alone. */
export function SourceBadge({ source }: { source: LayoutSource }) {
  const Icon = source === 'custom' ? User : Users
  return (
    <span className="inline-flex h-5 items-center gap-1 rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">
      <Icon className="size-3" aria-hidden />
      {source === 'custom' ? t('builder.source.custom') : t('builder.source.default')}
    </span>
  )
}
