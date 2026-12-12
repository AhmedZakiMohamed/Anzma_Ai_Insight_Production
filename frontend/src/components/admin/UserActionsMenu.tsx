import { Ellipsis } from 'lucide-react'
import type { AdminUser } from '@/api/normalize'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { usePermissions } from '@/api/hooks/usePermissions'
import { tf } from '@/lib/i18n'
import { userActions, type UserActionKind } from './userActions'

/** Row actions. A disabled item prints its reason under the label, so the reason is readable without hovering. */
export function UserActionsMenu({ user, meId, onAction }: { user: AdminUser; meId: number | undefined; onAction: (k: UserActionKind, u: AdminUser) => void }) {
  const items = userActions(user, meId, usePermissions().denyReason('users.manage'))
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={tf('users.actions.open', { name: user.displayName })} onClick={(e) => e.stopPropagation()}>
          <Ellipsis aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-64" onClick={(e) => e.stopPropagation()}>
        {items.map((a, i) => (
          <div key={a.kind}>
            {a.danger && items[i - 1] && !items[i - 1].danger && <DropdownMenuSeparator />}
            <DropdownMenuItem disabled={!!a.reason} onSelect={() => onAction(a.kind, user)} className="items-start">
              <a.icon aria-hidden />
              <span className="flex flex-col gap-0.5">
                {a.label}
                {a.reason && <span className="text-xs font-normal text-muted">{a.reason}</span>}
              </span>
            </DropdownMenuItem>
          </div>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
