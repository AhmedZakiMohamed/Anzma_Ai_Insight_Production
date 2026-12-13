import { Ban, KeyRound, MailPlus, MailX, ShieldCheck, Trash2, UserCheck, type LucideIcon } from 'lucide-react'
import type { AdminUser } from '@/api/normalize'
import { t } from '@/lib/i18n'

export type UserActionKind = 'editAccess' | 'resend' | 'revoke' | 'reset' | 'disable' | 'enable' | 'delete'

export interface UserActionDef {
  kind: UserActionKind
  label: string
  icon: LucideIcon
  danger?: boolean
  /** Why the action is unavailable; undefined when it can run. */
  reason?: string
}

const ICON: Record<UserActionKind, LucideIcon> = {
  editAccess: ShieldCheck, resend: MailPlus, revoke: MailX, reset: KeyRound, disable: Ban, enable: UserCheck, delete: Trash2,
}
const LABEL = {
  editAccess: 'admin.action.editAccess', resend: 'admin.action.resend', revoke: 'admin.action.revoke', reset: 'admin.action.reset',
  disable: 'admin.action.disable', enable: 'admin.action.enable', delete: 'admin.action.deleteUser',
} as const

/** Actions per status, enabled by the server flags can_disable / can_delete. Disabled ones carry the reason; `denied` (missing users.manage) wins. */
export function userActions(u: AdminUser, meId: number | undefined, denied?: string): UserActionDef[] {
  const self = u.id === meId
  // The server answers CANNOT_MODIFY_SELF to every action on your own account: say so before sending anything.
  const make = (kind: UserActionKind, reason?: string, danger?: boolean): UserActionDef => ({
    kind, label: t(LABEL[kind]), icon: ICON[kind], reason: denied ?? (self ? t('users.reason.self') : reason), danger,
  })
  const disableReason = u.canDisable ? undefined
    : self ? t('users.reason.self')
    : u.roles.some((r) => r.name === 'Administrator') ? t('users.reason.lastAdmin')
    : t('users.reason.server')
  const deleteReason = u.canDelete ? undefined
    : self ? t('users.reason.self')
    : u.status === 'active' ? t('users.reason.disableFirst')
    : t('users.reason.server')
  if (u.status === 'active') return [make('editAccess'), make('reset'), make('disable', disableReason, true), make('delete', deleteReason, true)]
  if (u.status === 'pending') return [make('resend'), make('revoke'), make('delete', deleteReason, true)]
  // Disabled, or a status this UI does not know: only enable (disabled) and delete are offered, both gated by the server flags.
  if (u.status === 'disabled') return [make('enable'), make('delete', deleteReason, true)]
  return [make('delete', deleteReason, true)]
}
