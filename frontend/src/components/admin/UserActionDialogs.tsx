import { tf, t } from '@/lib/i18n'
import { AdminConfirmDialog } from './AdminConfirmDialog'
import { TypedConfirmDialog } from './TypedConfirmDialog'
import type { useUserActions } from './useUserActions'

/** Confirmations for disable, revoke invite and delete. The button wording matches the menu item and the toast. */
export function UserActionDialogs({ actions, onCloseFocus }: { actions: ReturnType<typeof useUserActions>; onCloseFocus?: () => boolean }) {
  const { dialog, close, confirm, pending } = actions
  const user = dialog?.user
  const common = { open: !!dialog, pending, onCloseFocus, onConfirm: confirm, onOpenChange: (o: boolean) => { if (!o) close() } }
  if (dialog?.kind === 'delete' && user)
    return (
      <TypedConfirmDialog
        {...common}
        destructive
        expected={user.email}
        title={tf('users.delete.title', { name: user.displayName })}
        body={user.dashboardsOwned > 0
          ? `${t('users.delete.body')} ${tf(user.dashboardsShared > 0 ? 'users.delete.dashboards.shared' : 'users.delete.dashboards', { n: user.dashboardsOwned, shared: user.dashboardsShared })}`
          : t('users.delete.body')}
        confirmLabel={t('admin.action.deleteUser')}
      />
    )
  const revoke = dialog?.kind === 'revoke'
  return (
    <AdminConfirmDialog
      {...common}
      destructive={revoke}
      title={user ? tf(revoke ? 'users.revoke.title' : 'users.disable.title', { name: user.displayName }) : ''}
      body={t(revoke ? 'users.revoke.body' : 'users.disable.body')}
      confirmLabel={t(revoke ? 'admin.action.revoke' : 'admin.action.disable')}
    />
  )
}
