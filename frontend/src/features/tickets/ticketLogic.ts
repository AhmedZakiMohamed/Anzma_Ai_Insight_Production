// Pure helpers of the ticket screens. The server stays the authority on every rule.
import type { RawRequestDraft } from '../../api/models/chat.ts'
import type { Ticket, TicketPriority, TicketRequestBody } from '../../api/models/tickets.ts'

export const TICKET_STATUSES = ['new', 'in_progress', 'waiting', 'resolved'] as const
export const PRIORITIES = ['urgent', 'normal', 'low'] as const

/** Time left until due (or since it); for a resolved ticket, how early or late it was resolved. null = unreadable due time. */
export function dueState(dueAt: string, resolvedAt: string | null, now: number) {
  const due = Date.parse(dueAt)
  if (Number.isNaN(due)) return null
  const end = resolvedAt ? Date.parse(resolvedAt) : now
  return { late: end > due, done: !!resolvedAt, seconds: Math.round(Math.abs(due - end) / 1000) }
}

/** A reason, note, question or answer must not be blank. */
export const canSend = (text: string) => text.trim().length > 0

/** The unresolved ticket among an incident's tickets (at most one exists). */
export const openTicket = (items: Ticket[] | undefined) => items?.find((t) => t.status !== 'resolved')

/** Whether the Incidents screen must withhold "Resolve" (acknowledge stays): an open ticket, or the lookup is still running. */
export const resolveBlocked = (q: { pending: boolean; items?: Ticket[] }) => q.pending || !!openTicket(q.items)

export const soonestFirst = (items: Ticket[]) => [...items].sort((a, b) => Date.parse(a.due_at) - Date.parse(b.due_at))

export interface RequestDraft {
  title: string
  buildingId: string
  system: string
  equipment: string
  priority: TicketPriority
  teamId: string
  notes: string
  /** Both optional: empty means the on-duty person and the team's hours. */
  assignee?: string
  due?: string
}
export const emptyRequest = (): RequestDraft => ({ title: '', buildingId: '', system: '', equipment: '', priority: 'normal', teamId: '', notes: '' })

/** The form the assistant prepared; what it left out stays empty for the user to choose. */
export const draftFromChat = (d: RawRequestDraft): RequestDraft => ({
  title: d.title ?? '', buildingId: d.building_id ? String(d.building_id) : '', system: d.system_type_code ?? '',
  equipment: d.equipment ?? '', priority: PRIORITIES.includes(d.priority) ? d.priority : 'normal',
  teamId: d.team_id ? String(d.team_id) : '', notes: d.notes ?? '',
})

export function requestErrors(d: RequestDraft) {
  const e: Partial<Record<'title' | 'building' | 'team', true>> = {}
  if (!canSend(d.title)) e.title = true
  if (!d.buildingId) e.building = true
  if (!d.teamId) e.team = true
  return e
}

/** Call only with a draft that has no `requestErrors`. */
export const requestBody = (d: RequestDraft): TicketRequestBody => ({
  title: d.title.trim(), building_id: Number(d.buildingId), system_type_code: d.system || null,
  equipment: d.equipment.trim() || null, priority: d.priority, team_id: Number(d.teamId), notes: d.notes.trim(),
  ...(d.assignee ? { assignee_user_id: Number(d.assignee) } : {}),
  // the input gives local time; the server takes an instant
  ...(d.due ? { due_at: new Date(d.due).toISOString() } : {}),
})
