import { FlaskConical } from 'lucide-react'
import { USE_MOCKS } from '@/mocks'
import { isMock, type MockModule } from '@/mocks/mode'
import { getMockModules } from '@/mocks/auth'
import { t, tf } from '@/lib/i18n'

/** Dev-only marker for screens served from src/mocks. With `module` it follows that module's switch; renders nothing when real data is served. */
export function MockBadge({ module }: { module?: MockModule }) {
  if (module ? !isMock(module) : !USE_MOCKS) return null
  const modules = module ? null : getMockModules()
  return (
    <>
    <span className="inline-flex h-5 items-center gap-1 rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">
      <FlaskConical className="size-3" aria-hidden />
      {t('mock.badge')}
    </span>
    {modules && (
      <span className="inline-flex h-5 items-center rounded-sm border border-border-strong bg-surface-2 px-1.5 text-xs text-muted">
        {tf('mock.modules', { modules: modules.length ? modules.join(', ') : t('mock.modules.none') })}
      </span>
    )}
    </>
  )
}
