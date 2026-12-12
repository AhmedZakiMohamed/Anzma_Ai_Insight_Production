import { useModules } from '@/api/hooks/useModules'
import { GlobalFilters } from '@/components/filters/GlobalFilters'
import { ConnectionBadge } from '@/components/states'
import { ThemeToggle } from './ThemeToggle'
import { UserMenu } from './UserMenu'

export function TopBar() {
  const { isModuleEnabled } = useModules()
  return (
    <header className="flex min-h-12 shrink-0 items-center gap-2 border-b border-border bg-surface px-4 py-1.5">
      <GlobalFilters />
      <div className="ms-auto flex items-center gap-2">
        {isModuleEnabled('alerts') && <ConnectionBadge />}
        <ThemeToggle />
        <UserMenu />
      </div>
    </header>
  )
}
