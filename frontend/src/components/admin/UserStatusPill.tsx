import { isUserStatus, type UserStatus } from '@/api/normalize'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { USER_STATUS_ICON } from './userStatusIcon'

// Neutral / ok / offline tokens only: user status is not a severity.
const PILL: Record<UserStatus, string> = {
  pending: 'border-[1.5px] border-border-strong bg-transparent text-text',
  active: 'border-transparent bg-ok-bg text-ok',
  disabled: 'border-transparent bg-offline-bg text-offline',
}

export function UserStatusPill({ status }: { status: string }) {
  // An unknown status string is shown as plain text, never mapped to a known state.
  if (!isUserStatus(status)) return <span className="text-xs text-muted">{status || t('common.dash')}</span>
  const Icon = USER_STATUS_ICON[status]
  const pill = PILL[status]
  return (
    <span className={cn('inline-flex h-5 items-center gap-1 rounded-full border px-2 text-xs font-medium', pill)}>
      <Icon className="size-3" aria-hidden />
      {t(`user.status.${status}`)}
    </span>
  )
}
