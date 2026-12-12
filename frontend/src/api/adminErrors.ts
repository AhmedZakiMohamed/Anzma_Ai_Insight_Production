import { t, tDynamic } from '@/lib/i18n'
import type { ApiError } from './errors'

/** Known administration error codes get our own copy; anything else shows the server's message. */
export function adminErrorMessage(e: ApiError): string {
  const known = tDynamic(`admin.error.${e.code}`, 'admin.error.unknown')
  return known === t('admin.error.unknown') ? e.message || known : known
}
