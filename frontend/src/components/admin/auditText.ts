import { ACCESS_GRANTED_ACTION, type AuditEntry } from '@/api/normalize'
import { t } from '@/lib/i18n'

export const KNOWN_ACTIONS = [
  'role.created', 'role.updated', 'role.deleted',
  'user.updated', 'user.disabled', 'user.enabled', 'user.deleted', 'user.access_updated',
  'auth.invite_created', 'auth.invite_resent', 'auth.invite_revoked',
  ACCESS_GRANTED_ACTION,
  'auth.password_reset_link_created', 'auth.password_reset_requested', 'auth.invite_accepted', 'auth.password_reset',
] as const
type KnownAction = (typeof KNOWN_ACTIONS)[number]
const isKnown = (a: string): a is KnownAction => (KNOWN_ACTIONS as readonly string[]).includes(a)

/** The action list is open: unknown actions are shown as the plain code. */
export const auditActionLabel = (action: string) => (isKnown(action) ? t(`audit.action.${action}`) : action)

/** Open list (sample also has `api_endpoint`); unknown types are shown as the plain code. */
export const TARGET_TYPES = ['user', 'role', 'api_endpoint'] as const
const TARGET_LABELS: Record<string, 'audit.target.user' | 'audit.target.role' | 'audit.target.api_endpoint'> = { user: 'audit.target.user', role: 'audit.target.role', api_endpoint: 'audit.target.api_endpoint' }
export const targetTypeLabel = (type: string) => (TARGET_LABELS[type] ? t(TARGET_LABELS[type]) : type)

/** Drawer link for a target that can still exist (users and roles that were not just deleted); otherwise undefined. */
export function auditTargetLink(e: Pick<AuditEntry, 'action' | 'targetType' | 'targetId'>): string | undefined {
  if (e.action.endsWith('.deleted')) return undefined
  if (e.targetType === 'user') return `/admin/users?user=${encodeURIComponent(e.targetId)}`
  if (e.targetType === 'role') return `/admin/roles?role=${encodeURIComponent(e.targetId)}`
  return undefined
}
