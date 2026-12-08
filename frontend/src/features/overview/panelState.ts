import type { UseQueryResult } from '@tanstack/react-query'
import type { PanelStateProps } from '@/components/data/Panel'

/** Loading and error props for a Panel; an error with data on screen keeps showing the data. */
export function panelState(q: UseQueryResult<unknown>): PanelStateProps {
  return { loading: q.isPending, error: q.isError && !q.data ? q.error : undefined, onRetry: () => void q.refetch() }
}
