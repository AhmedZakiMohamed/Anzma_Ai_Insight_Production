import { t } from '@/lib/i18n'
import { isApiError } from './errors'

export type WriteFailure = 'forbidden' | 'busy' | 'notFound' | 'invalid' | 'unavailable' | 'network' | 'generic'

/** Classifies a failed POST /alerts/run or /alerts/{id}/explain. Server text is never shown. */
export function writeFailure(e: unknown): WriteFailure {
  if (!isApiError(e)) return 'generic'
  if (e.status === 0) return 'network'
  if (e.status === 403 || e.status === 401) return 'forbidden'
  if (e.status === 404) return 'notFound'
  if (e.status === 409 || e.status === 423 || e.status === 429) return 'busy'
  if (e.status === 400 || e.status === 422) return 'invalid'
  if (e.status >= 500) return 'unavailable'
  return 'generic'
}

export const runFailureMessage = (e: unknown) => t(`alerts.run.error.${writeFailure(e)}`)
export const explainFailureMessage = (e: unknown) => t(`alerts.explain.error.${writeFailure(e)}`)
