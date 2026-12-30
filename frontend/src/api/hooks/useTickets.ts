import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { t, tf } from '@/lib/i18n'
import { isMock } from '@/mocks/mode'
import { mockCreateTicket, mockTicket, mockTicketAction, mockTicketList, mockTicketOptions } from '@/mocks/tickets'
import { request } from '../client'
import type { ApiError } from '../errors'
import { keys } from '../keys'
import type { TicketDetail, TicketList, TicketOptions, TicketRequestBody, TicketStatus } from '../models/tickets'

export interface TicketQuery {
  mine?: boolean
  status?: TicketStatus
  incident_id?: number
  limit: number
  offset?: number
}

/** Unset filters are left out of the URL. */
const toParams = ({ mine, ...rest }: TicketQuery): Record<string, string | number> => ({
  ...(Object.fromEntries(Object.entries(rest).filter(([, v]) => v !== undefined)) as Record<string, string | number>),
  ...(mine ? { mine: 'true' } : {}),
})

const listOptions = (query: TicketQuery, mock: boolean) => ({
  queryKey: keys.tickets.list(query, mock),
  queryFn: () => (mock ? mockTicketList(query) : request<TicketList>('/tickets', { query: toParams(query) })),
  // Tickets are opened by the server's timer, so an open screen has to ask again.
  refetchInterval: 60_000,
})

export function useTickets(query: TicketQuery, enabled = true) {
  return useQuery({ ...listOptions(query, isMock('tickets')), enabled, placeholderData: keepPreviousData })
}

/** The caller's unresolved tickets: the API filters one status at a time, so this asks for both open ones. */
export function useMyOpenTickets(limit: number) {
  const mock = isMock('tickets')
  return useQueries({
    queries: (['new', 'in_progress', 'waiting'] as const).map((status) => listOptions({ mine: true, status, limit }, mock)),
    combine: (results) => ({
      data: results.every((r) => r.data)
        ? { items: results.flatMap((r) => r.data!.items), total: results.reduce((n, r) => n + r.data!.total, 0) }
        : undefined,
      isPending: results.some((r) => r.isPending),
      isFetching: results.some((r) => r.isFetching),
      error: results.find((r) => r.error)?.error ?? null,
      refetch: () => { results.forEach((r) => void r.refetch()) },
    }),
  })
}

export function useTicket(id: number | undefined) {
  const mock = isMock('tickets')
  return useQuery({
    queryKey: keys.tickets.detail(id ?? -1, mock),
    queryFn: () => (mock ? mockTicket(id!) : request<TicketDetail>(`/tickets/${id}`)),
    enabled: id !== undefined,
    refetchInterval: 60_000,
  })
}

export function useTicketOptions(enabled: boolean) {
  const mock = isMock('tickets')
  return useQuery({
    queryKey: keys.tickets.options(mock),
    queryFn: () => (mock ? mockTicketOptions() : request<TicketOptions>('/tickets/options')),
    enabled,
  })
}

export type TicketAction =
  | { action: 'start'; body?: undefined }
  | { action: 'assign'; body: { owner_user_id: number; helper_user_ids: number[] } }
  | { action: 'resolve'; body: { reason: string } }
  | { action: 'reopen'; body: { note: string } }
  | { action: 'confirm'; body: { approved: boolean; note: string } }
  | { action: 'due'; body: { due_at: string } }
  | { action: 'hand-over'; body: { owner_user_id: number; reason: string } }
  | { action: 'send-back'; body: { note: string } }
  | { action: 'move'; body: { team_id: number; reason: string } }
  | { action: 'solution'; body: { approved: boolean; reason: string } }
  | { action: 'messages'; body: { kind: 'question' | 'answer'; text: string } }

const DONE = { start: 'ticket.done.start', assign: 'ticket.done.assign', resolve: 'ticket.done.resolve', reopen: 'ticket.done.reopen',
  confirm: 'ticket.done.confirm', due: 'ticket.done.due', 'hand-over': 'ticket.done.handOver', 'send-back': 'ticket.done.sendBack', move: 'ticket.done.move' } as const

/** Never optimistic. Resolving also resolves the incident, so those screens are refetched too. Refusals are shown as sent. */
function useTicketMutation<V>(fn: (v: V) => Promise<TicketDetail>, done: (v: V, r: TicketDetail) => string) {
  const qc = useQueryClient()
  const refresh = () => Promise.all(
    [keys.tickets.all, keys.incidents.all, keys.alerts.all, keys.dashboard.overviewAll].map((queryKey) => qc.invalidateQueries({ queryKey })),
  )
  return useMutation<TicketDetail, ApiError, V>({
    mutationFn: fn,
    onSuccess: async (r, v) => { toast.success(done(v, r)); await refresh() },
    onError: async (e) => { toast.error(e.message); if (e.status === 403 || e.status === 404 || e.status === 409) await refresh() },
  })
}

export function useTicketAction(id: number) {
  return useTicketMutation(
    ({ action, body }: TicketAction) =>
      isMock('tickets') ? mockTicketAction(id, action, { ...body }) : request<TicketDetail>(`/tickets/${id}/${action}`, { method: 'POST', body }),
    (v) => t(v.action === 'messages' ? (v.body.kind === 'question' ? 'ticket.done.ask' : 'ticket.done.answer')
      : v.action === 'solution' ? (v.body.approved ? 'ticket.done.approve' : 'ticket.done.unapprove') : DONE[v.action]),
  )
}

export function useCreateRequest() {
  return useTicketMutation(
    (body: TicketRequestBody) => (isMock('tickets') ? mockCreateTicket(body) : request<TicketDetail>('/tickets', { method: 'POST', body })),
    (_, r) => tf('ticket.done.create', { number: r.number }),
  )
}
