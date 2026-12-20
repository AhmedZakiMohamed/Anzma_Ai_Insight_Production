import { t } from '@/lib/i18n'
import type { ApiError } from './errors'

/**
 * Dashboard layout routes answer with a plain-string detail, so there are no error codes: map by status.
 * Sharing adds two 409 codes: DASHBOARD_CONFLICT (someone saved first) and DASHBOARD_HIDDEN_CONTENT (an editor cannot see everything on it).
 * 403 not permitted, 422 invalid layout (the server's sentence is kept), 503 storage unavailable.
 */
export function dashboardErrorMessage(e: ApiError): string {
  if (e.code === 'DASHBOARD_CONFLICT') return t('share.error.conflict')
  if (e.code === 'DASHBOARD_HIDDEN_CONTENT') return t('share.error.hidden')
  if (e.status === 428) return t('share.error.conflict')
  if (e.status === 403) return t('builder.error.forbidden')
  if (e.status === 422) return e.message ? `${t('builder.error.invalid')} ${e.message}` : t('builder.error.invalid')
  if (e.status === 503) return t('builder.error.unavailable')
  return e.message || t('state.error.fallback')
}

/** A save refused because the dashboard changed underneath you, or because saving would remove content you cannot see. */
export const isSaveConflict = (e: unknown): e is ApiError =>
  !!e && typeof e === 'object' && 'code' in e && ((e as ApiError).code === 'DASHBOARD_CONFLICT' || (e as ApiError).code === 'DASHBOARD_HIDDEN_CONTENT' || (e as ApiError).status === 428)
