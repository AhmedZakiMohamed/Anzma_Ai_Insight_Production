import { isApiError } from '@/api/errors'
import { t, tf } from '@/lib/i18n'

/** Server policy (docs/frontend-contract.md): 12 to 256 characters. The server stays authoritative. */
export const MIN_LENGTH = 12
export const MAX_LENGTH = 256

export interface PasswordErrors { current?: string; password?: string; confirm?: string; form?: string }

/** Client-side convenience checks for a new password and its confirmation. */
export function checkNewPassword(password: string, confirm: string): PasswordErrors {
  if (password.length < MIN_LENGTH) return { password: t('account.password.tooShort') }
  if (password.length > MAX_LENGTH) return { password: t('account.password.tooLong') }
  if (confirm !== password) return { confirm: t('account.password.mismatch') }
  return {}
}

/**
 * Maps a failed request to a field or form error. Policy (AUTH_PASSWORD_POLICY, or a 422 validation) shows the server's
 * message on the password field; rate limits show the server's Retry-After; an unknown 4xx code shows the server message;
 * 5xx and anything unreadable show `generic`. Nothing here ever includes a token or a password.
 */
export function serverPasswordErrors(error: unknown, generic: string): PasswordErrors {
  if (!isApiError(error)) return { form: generic }
  if (error.status === 0) return { form: t('account.error.network') }
  if (error.code === 'AUTH_PASSWORD_POLICY' || error.status === 422) return { password: error.message || generic }
  if (error.code === 'AUTH_RATE_LIMITED' || error.status === 429)
    return { form: error.retryAfter ? tf('account.error.rateLimited', { n: error.retryAfter }) : t('account.error.rateLimited.unknown') }
  if (error.status >= 400 && error.status < 500 && error.message) return { form: error.message }
  return { form: generic }
}
