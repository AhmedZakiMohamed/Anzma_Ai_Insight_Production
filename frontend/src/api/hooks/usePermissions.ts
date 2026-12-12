import { t } from '@/lib/i18n'
import { useMe } from './useMe'

/**
 * The only reader of /auth/me permissions. The server stays the authority: this only decides what to show enabled.
 * "*" = everything; auth disabled = everything; otherwise an exact code match.
 * While /auth/me is loading `isPending` is true and `can` answers true, so nothing flashes away.
 */
export function usePermissions() {
  const { data, isPending } = useMe()
  const can = (code: string): boolean => {
    if (!data) return true
    if (data.authDisabled) return true
    return data.permissions.includes('*') || data.permissions.includes(code)
  }
  /** Tooltip text for a control that needs `code`; undefined when allowed. */
  const denyReason = (code: string): string | undefined => (can(code) ? undefined : t('perm.missing'))
  return { can, denyReason, isPending }
}
