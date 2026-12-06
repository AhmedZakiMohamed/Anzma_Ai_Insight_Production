import { ThemeToggle } from './ThemeToggle'
import { UserMenu } from './UserMenu'

export function TopBar() {
  return (
    <header className="flex h-12 shrink-0 items-center justify-end gap-1 border-b border-border bg-surface px-4">
      <ThemeToggle />
      <UserMenu />
    </header>
  )
}
