import { useState } from 'react'
import { useDeleteUser, useInvitationAction, useUserStatus } from '@/api/hooks/useAdminUsers'
import type { AdminUser } from '@/api/normalize'
import type { UserActionKind } from './userActions'

export type DialogKind = 'disable' | 'delete' | 'revoke'

/**
 * Runs row and drawer actions. Immediate ones (enable, resend, reset) fire at once; disable, delete and revoke ask first.
 * `editAccess` is the caller's (it opens the Access tab).
 */
export function useUserActions({ onEditAccess, onDeleted }: { onEditAccess: (u: AdminUser) => void; onDeleted: (u: AdminUser) => void }) {
  const [dialog, setDialog] = useState<{ kind: DialogKind; user: AdminUser } | null>(null)
  const status = useUserStatus()
  const del = useDeleteUser()
  const inv = useInvitationAction()

  const run = (kind: UserActionKind, user: AdminUser) => {
    const label = user.displayName
    if (kind === 'editAccess') onEditAccess(user)
    else if (kind === 'enable') status.mutate({ id: user.id, label, to: 'enable' })
    else if (kind === 'resend' || kind === 'reset') inv.mutate({ id: user.id, label, kind })
    else setDialog({ kind, user })
  }
  const close = () => setDialog(null)
  const confirm = () => {
    if (!dialog) return
    const { kind, user } = dialog
    const label = user.displayName
    if (kind === 'disable') status.mutate({ id: user.id, label, to: 'disable' }, { onSettled: close })
    else if (kind === 'revoke') inv.mutate({ id: user.id, label, kind: 'revoke' }, { onSettled: close })
    else del.mutate({ id: user.id, label, confirmEmail: user.email }, { onSuccess: () => onDeleted(user), onSettled: close })
  }
  const pending = status.isPending || del.isPending || inv.isPending
  return { dialog, run, close, confirm, pending, busyUserId: status.variables?.id ?? inv.variables?.id }
}
