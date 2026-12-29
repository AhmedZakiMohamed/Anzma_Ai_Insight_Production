import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { mockIncidentDetail, mockIncidentEvidence, mockIncidents, mockSetIncidentStatus } from '@/mocks/incidents'
import { isMock } from '@/mocks/mode'
import { t } from '@/lib/i18n'
import type { IncidentsList } from '../models/incidents'
import type { RawIncidentDetail, RawIncidentEvidence } from '../models/incident_draft'
import { request } from '../client'
import { isApiError, type ApiError } from '../errors'
import { keys } from '../keys'
import {
  incidentFiltersToQuery, normalizeIncidentDetail, normalizeIncidentEvidence, normalizeIncidentList,
  type IncidentEvidence, type IncidentFilters, type IncidentTransition,
} from '../normalize'

/** GET /incidents. Ranked by the server; no paging. System and building are server filters. Shared by the page and the overview widget. */
export function useIncidents(filters: IncidentFilters) {
  const mock = isMock('incidents')
  return useQuery({
    queryKey: keys.incidents.list(filters, mock),
    queryFn: async () =>
      normalizeIncidentList(mock ? await mockIncidents(filters) : await request<IncidentsList>('/incidents', { query: incidentFiltersToQuery(filters) })),
    placeholderData: keepPreviousData,
  })
}

/** GET /incidents/{id}: the list item plus recommended_actions; the alerts are only ids. */
export function useIncident(id: number | undefined) {
  const mock = isMock('incidents')
  return useQuery({
    queryKey: keys.incidents.detail(id ?? -1, mock),
    queryFn: async () =>
      normalizeIncidentDetail(mock ? await mockIncidentDetail(id!) : await request<RawIncidentDetail>(`/incidents/${id}`)),
    enabled: id !== undefined,
  })
}

/** GET /incidents/{id}/evidence: per-alert evidence with every row re-verified (not the single-alert shape). */
export function useIncidentEvidence(id: number | undefined) {
  const mock = isMock('incidents')
  return useQuery({
    queryKey: keys.incidents.evidence(id ?? -1, mock),
    queryFn: async (): Promise<IncidentEvidence> =>
      normalizeIncidentEvidence(mock ? await mockIncidentEvidence(id!) : await request<RawIncidentEvidence>(`/incidents/${id}/evidence`)),
    enabled: id !== undefined,
  })
}

/** The incident is not in the state the screen assumed (changed by someone else, or gone). The screen refetches it. */
const isStale = (e: unknown) => isApiError(e) && (e.status === 409 || e.status === 404 || e.status === 422)

/**
 * POST /incidents/{id}/status, body `{ status }`. Never optimistic: the screen changes only after the refetch.
 * The response body is not read (never sampled). Success invalidates incidents, alerts and the overview;
 * a conflict or stale state refetches the incident and says so; any other error is toasted as is.
 */
export function useIncidentStatus() {
  const qc = useQueryClient()
  const mock = isMock('incidents')
  return useMutation<void, ApiError, { id: number; status: IncidentTransition; title: string }>({
    mutationFn: async ({ id, status }) => {
      if (mock) await mockSetIncidentStatus(id, status)
      else await request<unknown>(`/incidents/${id}/status`, { method: 'POST', body: { status } })
    },
    onSuccess: async (_, { status, title }) => {
      toast.success(t(`incident.done.${status}`), { description: title })
      await Promise.all([
        qc.invalidateQueries({ queryKey: keys.incidents.all }),
        qc.invalidateQueries({ queryKey: keys.alerts.all }),
        qc.invalidateQueries({ queryKey: keys.dashboard.overviewAll }),
      ])
    },
    onError: async (e) => {
      // An open ticket is not a stale screen: say which ticket, as the server wrote it.
      if (e.code === 'INCIDENT_HAS_OPEN_TICKET') {
        toast.error(e.message)
        await qc.invalidateQueries({ queryKey: keys.tickets.all })
      } else if (isStale(e)) {
        toast.error(t('incident.error.stale'))
        await qc.invalidateQueries({ queryKey: keys.incidents.all })
      } else {
        toast.error(e.message)
      }
    },
  })
}
