import type { IncidentStatus, IncidentTransition } from '@/api/normalize'

export const STEPS: IncidentStatus[] = ['open', 'acknowledged', 'resolved']

/** The only valid next status; `resolved` is final. No skipping, no going back. */
export const NEXT_STATUS: Record<IncidentStatus, IncidentTransition | undefined> = {
  open: 'acknowledged',
  acknowledged: 'resolved',
  resolved: undefined,
}
