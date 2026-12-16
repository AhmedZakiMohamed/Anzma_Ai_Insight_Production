import { FlaskConical } from 'lucide-react'
import { isMock, type MockModule } from '@/mocks/mode'
import { t } from '@/lib/i18n'

/** Dev-only marker for screens served from src/mocks. Follows the module's switch; renders nothing when real data is served. */
export function MockBadge({ module }: { module: MockModule }) {
  if (!isMock(module)) return null
  return (
    <span className="inline-flex h-5 items-center gap-1 rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">
      <FlaskConical className="size-3" aria-hidden />
      {t('mock.badge')}
    </span>
  )
}
