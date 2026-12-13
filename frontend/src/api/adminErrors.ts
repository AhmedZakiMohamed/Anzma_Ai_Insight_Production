import { t, tDynamic } from '@/lib/i18n'
import type { ApiError } from './errors'

/** Known administration error codes get our own copy; anything else shows the server's message. */
export function adminErrorMessage(e: ApiError): string {
  const known = tDynamic(`admin.error.${e.code}`, 'admin.error.unknown')
  if (known !== t('admin.error.unknown')) return known
  if (e.status === 403) return t('admin.error.AUTH_FORBIDDEN')
  return e.message || known
}

/** 503 from an email-sending endpoint: the work is done (user, token) but the mail did not go out. A database outage is also 503 and is NOT this. */
export const isEmailNotSent = (e: ApiError) => e.status === 503 && e.code !== 'ADMIN_DATABASE_UNAVAILABLE'
