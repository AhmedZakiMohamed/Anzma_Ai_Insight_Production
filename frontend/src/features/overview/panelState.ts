import type { UseQueryResult } from '@tanstack/react-query'
import type { PanelStateProps } from '@/components/data/Panel'

/** True when a query failed with nothing to show; the page renders one ErrorState for it. A refetch error with data on screen keeps the data. */
export const hardFailed = (q: UseQueryResult<unknown>) => q.isError && !q.data

/** Loading prop for a Panel. Errors are handled once per query at page level. */
export function panelState(q: UseQueryResult<unknown>): PanelStateProps {
  return { loading: q.isPending }
}
