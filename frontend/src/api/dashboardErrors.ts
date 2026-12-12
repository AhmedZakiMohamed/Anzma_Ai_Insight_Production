import { t } from '@/lib/i18n'
import type { ApiError } from './errors'

/**
 * Dashboard layout routes answer with a plain-string detail, so there are no error codes: map by status.
 * 403 not permitted, 422 invalid layout (the server's sentence is kept), 503 storage unavailable.
 */
export function dashboardErrorMessage(e: ApiError): string {
  if (e.status === 403) return t('builder.error.forbidden')
  if (e.status === 422) return e.message ? `${t('builder.error.invalid')} ${e.message}` : t('builder.error.invalid')
  if (e.status === 503) return t('builder.error.unavailable')
  return e.message || t('state.error.fallback')
}
