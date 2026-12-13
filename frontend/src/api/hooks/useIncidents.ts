import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { USE_MOCKS } from '@/mocks'
import { mockIncidentDetail, mockIncidentEvidence, mockIncidents, mockSetIncidentStatus } from '@/mocks/incidents'
import { t } from '@/lib/i18n'
import type { Incident as RawIncident, IncidentsList } from '../models/incidents'
import type { RawIncidentDetail, RawIncidentEvidence } from '../models/incident_draft'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import {
  incidentFiltersToQuery, normalizeIncident, normalizeIncidentDetail,
  type IncidentFilters, type IncidentTransition,
} from '../normalize'

/** GET /incidents. Ranked by the server; no paging. System and building are server filters. */
export function useIncidents(filters: IncidentFilters) {
  return useQuery({
    queryKey: keys.incidents.list(filters),
    queryFn: async () => {
      const res = USE_MOCKS
        ? await mockIncidents(filters)
        : await request<IncidentsList>('/incidents', { query: incidentFiltersToQuery(filters) })
      return res.incidents.map(normalizeIncident)
    },
    placeholderData: keepPreviousData,
  })
}

/** GET /incidents/{id}: the list item plus recommended actions; alerts are only ids. Shape from backend code (docs/draft-shapes.md). */
export function useIncident(id: number | undefined) {
  return useQuery({
    queryKey: keys.incidents.detail(id ?? -1),
    queryFn: async () =>
      normalizeIncidentDetail(USE_MOCKS ? await mockIncidentDetail(id!) : await request<RawIncidentDetail>(`/incidents/${id}`)),
    enabled: id !== undefined,
  })
}

/** GET /incidents/{id}/evidence: per-alert evidence with every row re-verified (not the single-alert shape). Shape from backend code. */
export function useIncidentEvidence(id: number | undefined) {
  return useQuery({
    queryKey: keys.incidents.evidence(id ?? -1),
    queryFn: async (): Promise<RawIncidentEvidence> =>
      USE_MOCKS ? await mockIncidentEvidence(id!) : await request<RawIncidentEvidence>(`/incidents/${id}/evidence`),
    enabled: id !== undefined,
  })
}

/** POST /incidents/{id}/status. DRAFT response (the updated incident). Invalidates incidents and alerts, toasts the result. */
export function useIncidentStatus() {
  const qc = useQueryClient()
  return useMutation<unknown, ApiError, { id: number; status: IncidentTransition; title: string }>({
    mutationFn: async ({ id, status }) =>
      normalizeIncident(
        USE_MOCKS ? await mockSetIncidentStatus(id, status) : await request<RawIncident>(`/incidents/${id}/status`, { method: 'POST', body: { status } }),
      ),
    onSuccess: async (_, { status, title }) => {
      toast.success(t(`incident.done.${status}`), { description: title })
      await Promise.all([
        qc.invalidateQueries({ queryKey: keys.incidents.all }),
        qc.invalidateQueries({ queryKey: keys.alerts.all }),
      ])
    },
    onError: (e) => toast.error(e.message),
  })
}
