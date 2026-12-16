import { t } from '@/lib/i18n'
import { isApiError } from './errors'

/** True when the error is a caller-initiated cancellation (AbortController), not a failure. */
export const isAbort = (e: unknown) => e instanceof DOMException && e.name === 'AbortError'

/**
 * Readable message for a failed POST /chat. Server text is never shown: it can be an English sentence, a driver message or a
 * validation dump. 403 is split by code: AUTH_SCOPE_REQUIRED = the question cannot be answered for this account's scope.
 */
export function chatErrorMessage(e: unknown): string {
  if (!isApiError(e)) return t('chat.error.generic')
  if (e.status === 0) return t('chat.error.network')
  if (e.status === 403) return e.code === 'AUTH_SCOPE_REQUIRED' ? t('chat.error.scope') : t('chat.error.forbidden')
  if (e.status === 400 || e.status === 422) return t('chat.error.invalid')
  if (e.status === 429) return t('chat.error.busy')
  if (e.status === 503) return t('chat.error.unavailable')
  if (e.status >= 500) return t('chat.error.server')
  return t('chat.error.generic')
}
