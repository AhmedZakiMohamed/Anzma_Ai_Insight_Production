import { GlobalFilters } from '@/components/filters/GlobalFilters'
import { ConnectionBadge } from '@/components/states'
import { ThemeToggle } from './ThemeToggle'
import { UserMenu } from './UserMenu'

export function TopBar() {
  return (
    <header className="flex min-h-12 shrink-0 items-center gap-2 border-b border-border bg-surface px-4 py-1.5">
      <GlobalFilters />
      <div className="ms-auto flex items-center gap-2">
        <ConnectionBadge />
        <ThemeToggle />
        <UserMenu />
      </div>
    </header>
  )
}
