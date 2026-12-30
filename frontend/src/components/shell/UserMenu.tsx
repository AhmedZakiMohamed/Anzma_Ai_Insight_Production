import { useRef } from 'react'
import { useNavigate } from 'react-router'
import { CircleUser, LogOut, UserRound } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useMe } from '@/api/hooks/useMe'
import { useLogout } from '@/api/hooks/useLogout'
import { t, switchLanguage } from '@/lib/i18n'

export function UserMenu() {
  const { data: me } = useMe()
  const logout = useLogout()
  const navigate = useNavigate()
  const goingToAccount = useRef(false)
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={t('user.menu')}>
          <CircleUser aria-hidden />
          <span className="hidden max-w-40 truncate sm:inline">{me?.display_name || me?.email}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56"
        // Focus returns to the trigger on close; when navigating to Account the page heading takes focus instead.
        onCloseAutoFocus={(e) => { if (goingToAccount.current) { e.preventDefault(); goingToAccount.current = false } }}>
        <DropdownMenuLabel className="font-normal">
          <div className="font-medium">{me?.display_name || me?.email}</div>
          <div className="text-xs text-muted" dir="ltr">{me?.email}</div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => { goingToAccount.current = true; navigate('/account') }}>
          <UserRound aria-hidden />
          {t('user.account')}
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={switchLanguage}>{t('user.language')}</DropdownMenuItem>
        <DropdownMenuItem disabled={logout.isPending} onSelect={() => logout.mutate()}>
          <LogOut aria-hidden />
          {logout.isPending ? t('user.loggingOut') : t('user.logout')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
