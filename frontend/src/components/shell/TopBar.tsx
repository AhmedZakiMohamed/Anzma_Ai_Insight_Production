import { ConnectionBadge } from '@/components/states'
import { ThemeToggle } from './ThemeToggle'
import { UserMenu } from './UserMenu'

export function TopBar() {
  return (
    <header className="flex h-12 shrink-0 items-center justify-end gap-2 border-b border-border bg-surface px-4">
      <ConnectionBadge />
      <ThemeToggle />
      <UserMenu />
    </header>
  )
}
