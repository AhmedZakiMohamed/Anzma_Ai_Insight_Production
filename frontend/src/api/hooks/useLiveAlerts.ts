import { createContext, useContext } from 'react'
import type { Alert } from '../normalize'
import type { ConnectionState } from '../socket'

export interface LiveAlerts {
  state: ConnectionState
  /** Alerts that arrived since the last refresh. Matching first-page lists get them merged straight away. */
  pending: Alert[]
  /** Ids of alerts that arrived moments ago; rows use it for a brief highlight. */
  highlighted: ReadonlySet<number>
  clearPending: () => void
  /** Opens a fresh socket after the connection was stopped. */
  retry: () => void
  subscribe: (fn: (a: Alert) => void) => () => void
}

export const LiveAlertsContext = createContext<LiveAlerts | null>(null)

export function useLiveAlerts(): LiveAlerts {
  const v = useContext(LiveAlertsContext)
  if (!v) throw new Error('useLiveAlerts must be used inside SocketProvider')
  return v
}
