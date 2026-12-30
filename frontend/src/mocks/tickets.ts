// DRAFT mock of the /tickets routes (dev only, per module, see ./mode.ts). Invented values in the shape of API_STAGE1.md, not samples.
// State is in memory; the signed-in mock user (id 1) may do whatever the status allows. ?mock=error | slow | empty | forbidden.
import { ApiError } from '@/api/errors'
import type { TeamPerson } from '@/api/models/teams'
import type { TicketActions, TicketDetail, TicketList, TicketOptions, TicketRequestBody, TicketStatus } from '@/api/models/tickets'
import { mockScopeOptions } from './admin'
import { mockVariant } from './mode'

const PEOPLE: TeamPerson[] = [
  { user_id: 1, name: 'Mock Operator', email: 'operator@example.test' },
  { user_id: 2, name: 'Sample Technician', email: 'technician@example.test' },
]
const TEAMS = [{ id: 1, name: 'Sample team' }]

async function gate() {
  const m = mockVariant()
  await new Promise<void>((r) => setTimeout(r, m === 'slow' ? 3000 : 300))
  if (m === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the tickets request failed.')
  if (m === 'forbidden') throw new ApiError(403, 'AUTH_FORBIDDEN', 'This account does not have permission for this action.')
}

const hours = (n: number) => new Date(Date.now() + n * 3_600_000).toISOString()
const actions = (status: TicketStatus): TicketActions => ({
  can_start: status === 'new', can_assign: status !== 'resolved', can_resolve: status !== 'resolved',
  can_reopen: status === 'resolved', can_ask: status !== 'resolved', can_answer: status !== 'resolved', can_approve: status === 'resolved',
  can_change_due: status !== 'resolved', can_move: false, can_hand_over: status !== 'resolved', can_send_back: false,
  can_confirm: status === 'waiting',
})
function make(id: number, p: Partial<TicketDetail>): TicketDetail {
  const status = p.status ?? 'new'
  return {
    id, number: `T-${String(id).padStart(4, '0')}`, title: '', kind: 'request', status, priority: 'normal', incident_id: null,
    building_id: 1, building_code: 'B1', system_type_code: null, equipment: null, team_id: 1, team_name: TEAMS[0].name,
    owner: PEOPLE[0], created_at: hours(-2), due_at: hours(22), resolved_at: null, validation: null, email_not_sent: false, escalated: false,
    helpers: [], notes: '', reason: null, solution_approved: false, past_solutions: [], resolved_by: null, messages: [], history: [], assignable: PEOPLE, helper_candidates: PEOPLE, hand_over_to: [PEOPLE[1]], move_teams: [], actions: actions(status), ...p,
  }
}
let tickets: TicketDetail[] = [
  make(1, { title: 'Sample incident ticket', kind: 'incident', incident_id: 18, priority: 'urgent', due_at: hours(-1), email_not_sent: true }),
  make(2, { title: 'Sample request', status: 'in_progress' }),
]

const find = (id: number) => {
  const found = tickets.find((t) => t.id === id)
  if (!found) throw new ApiError(404, 'NOT_FOUND', 'Ticket not found.')
  return found
}

export async function mockTicketList(q: { status?: TicketStatus; incident_id?: number; limit: number; offset?: number }): Promise<TicketList> {
  await gate()
  if (mockVariant() === 'empty') return { items: [], total: 0 }
  const items = tickets.filter((t) => (!q.status || t.status === q.status) && (!q.incident_id || t.incident_id === q.incident_id))
  return { items: items.slice(q.offset ?? 0, (q.offset ?? 0) + q.limit), total: items.length }
}
export async function mockTicket(id: number): Promise<TicketDetail> {
  await gate()
  return find(id)
}
export async function mockTicketOptions(): Promise<TicketOptions> {
  await gate()
  const o = await mockScopeOptions()
  return { teams: TEAMS.map((x) => ({ ...x, can_direct: true, members: PEOPLE })), buildings: o.buildings.map((b) => ({ ...b, any_system: true })), system_types: o.system_types }
}
export async function mockCreateTicket(body: TicketRequestBody): Promise<TicketDetail> {
  await gate()
  const { notes, assignee_user_id, due_at, ...rest } = body
  const created = make(Math.max(0, ...tickets.map((t) => t.id)) + 1, {
    ...rest, notes, team_name: TEAMS[0].name,
    ...(assignee_user_id ? { owner: PEOPLE.find((p) => p.user_id === assignee_user_id) ?? null } : {}), ...(due_at ? { due_at } : {}),
  })
  tickets = [created, ...tickets]
  return created
}
export async function mockTicketAction(id: number, action: string, body: Record<string, unknown>): Promise<TicketDetail> {
  await gate()
  const t = { ...find(id) }
  const text = String(body.text ?? '')
  if (action === 'start') t.status = 'in_progress'
  if (action === 'assign') {
    t.owner = PEOPLE.find((p) => p.user_id === body.owner_user_id) ?? null
    t.helpers = PEOPLE.filter((p) => (body.helper_user_ids as number[]).includes(p.user_id))
  }
  if (action === 'confirm') Object.assign(t, body.approved ? { status: 'resolved', validation: 'person' } : { status: 'in_progress', reason: null, resolved_at: null, resolved_by: null })
  if (action === 'hand-over') t.owner = PEOPLE.find((p) => p.user_id === body.owner_user_id) ?? null
  if (action === 'due') t.due_at = String(body.due_at)
  if (action === 'resolve') Object.assign(t, { status: 'waiting', reason: String(body.reason), resolved_at: hours(0), resolved_by: PEOPLE[0] })
  if (action === 'reopen') Object.assign(t, { status: 'in_progress', reason: null, resolved_at: null, resolved_by: null, validation: null, solution_approved: false })
  if (action === 'solution') t.solution_approved = Boolean(body.approved)
  if (action === 'messages') {
    t.messages = [...t.messages, { id: t.messages.length + 1, kind: body.kind as 'question' | 'answer', text, author: PEOPLE[0], created_at: hours(0) }]
  }
  t.actions = actions(t.status)
  t.history = [...t.history, { id: t.history.length + 1, action, detail: null, actor: PEOPLE[0], created_at: hours(0) }]
  tickets = tickets.map((x) => (x.id === id ? t : x))
  return t
}
