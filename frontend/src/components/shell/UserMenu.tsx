import { CircleUser, LogOut } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useMe } from '@/api/hooks/useMe'
import { useLogout } from '@/api/hooks/useLogout'
import { t } from '@/lib/i18n'

export function UserMenu() {
  const { data: me } = useMe()
  const logout = useLogout()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={t('user.menu')}>
          <CircleUser aria-hidden />
          <span className="hidden max-w-40 truncate sm:inline">{me?.display_name}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuLabel className="font-normal">
          <div className="font-medium">{me?.display_name}</div>
          <div className="text-xs text-muted" dir="ltr">{me?.email}</div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={logout.isPending} onSelect={() => logout.mutate()}>
          <LogOut aria-hidden />
          {logout.isPending ? t('user.loggingOut') : t('user.logout')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
