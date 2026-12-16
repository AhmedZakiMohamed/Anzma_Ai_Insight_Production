import { useMutation, useQueryClient } from '@tanstack/react-query'
import { mockExplainAlert, mockRunDetection } from '@/mocks/alertWrites'
import { isMock } from '@/mocks/mode'
import type { RawDetectResult, RawExplainResult } from '../models/alert_writes'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'

/** Writes follow their own switch, and also the alerts switch: a mocked list holds mock ids, so a real write must never fire. */
const writesMocked = () => isMock('alertsWrites') || isMock('alerts')

/**
 * POST /alerts/run (permission alerts.run_detection). Creates alerts and incidents in the database; safe to repeat.
 * No client timeout (it may be slow), never retried, not optimistic. Success refetches alerts, overview and incidents.
 * The dialog shows the result and the errors, so nothing is toasted here.
 */
export function useRunDetection() {
  const qc = useQueryClient()
  return useMutation<RawDetectResult, ApiError>({
    retry: false,
    mutationFn: () => (writesMocked() ? mockRunDetection() : request<RawDetectResult>('/alerts/run', { method: 'POST' })),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: keys.alerts.all }),
        qc.invalidateQueries({ queryKey: keys.dashboard.overviewAll }),
        qc.invalidateQueries({ queryKey: keys.incidents.all }),
      ])
    },
  })
}

export interface ExplainVars { id: number; signal: AbortSignal }

/**
 * POST /alerts/{id}/explain?use_llm=true (permission alerts.explain). Needs the local AI model; when it is down the backend
 * answers from the stored evidence (ai_source "fallback") or with nothing ("rules"). The server also stores the explanation, so
 * success refetches that alert only. No client timeout; the caller cancels through `signal`.
 */
export function useExplainAlert() {
  const qc = useQueryClient()
  return useMutation<RawExplainResult, ApiError, ExplainVars>({
    retry: false,
    mutationFn: ({ id, signal }) =>
      writesMocked()
        ? mockExplainAlert(signal)
        : request<RawExplainResult>(`/alerts/${id}/explain`, { method: 'POST', query: { use_llm: 'true' }, signal }),
    onSuccess: (_, { id }) => qc.invalidateQueries({ queryKey: keys.alerts.detailOf(id) }),
  })
}
