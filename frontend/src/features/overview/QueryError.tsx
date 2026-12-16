import { isForbidden } from '@/api/errors'
import { ErrorState, ForbiddenState } from '@/components/states'

/** Hard failure of an Overview query: 403 shows the forbidden state, anything else the error state with Retry. Never raw JSON. */
export function QueryError({ error, onRetry, bare }: { error: unknown; onRetry: () => void; bare?: boolean }) {
  return isForbidden(error)
    ? <ForbiddenState bare={bare} />
    : <ErrorState bare={bare} error={error} onRetry={onRetry} />
}
