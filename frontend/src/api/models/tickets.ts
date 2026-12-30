// Written by hand from docs/plans/specs/tickets/API_STAGE1.md; NOT sample-verified and not in openapi.json yet.
import type { TeamPerson } from './teams.ts'

export type TicketStatus = 'new' | 'in_progress' | 'waiting' | 'resolved'
export type TicketPriority = 'urgent' | 'normal' | 'low'

export interface Ticket {
  id: number
  number: string
  title: string
  kind: 'incident' | 'request'
  status: TicketStatus
  priority: TicketPriority
  incident_id: number | null
  building_id: number
  building_code: string | null
  system_type_code: string | null
  equipment: string | null
  team_id: number
  team_name: string
  owner: TeamPerson | null
  created_at: string
  due_at: string
  resolved_at: string | null
  /** Who confirmed the fix; null until confirmed. */
  validation: 'person' | 'system' | null
  email_not_sent: boolean
  /** The team manager was told it is overdue. */
  escalated: boolean
}
export interface TicketMessage {
  id: number
  kind: 'question' | 'answer'
  text: string
  author: TeamPerson | null
  created_at: string
}
export interface TicketHistory {
  id: number
  action: string
  /** Shape not fixed by the contract: rendered through SafeValue. */
  detail: unknown
  actor: TeamPerson | null
  created_at: string
}
export interface TicketActions {
  can_start: boolean
  can_assign: boolean
  can_resolve: boolean
  can_reopen: boolean
  can_ask: boolean
  can_answer: boolean
  /** Approve the reason as a solution, or remove the approval. */
  can_approve: boolean
  can_change_due: boolean
  can_move: boolean
  can_hand_over: boolean
  can_send_back: boolean
  can_confirm: boolean
}
export interface TicketDetail extends Ticket {
  helpers: TeamPerson[]
  notes: string | null
  reason: string | null
  solution_approved: boolean
  /** Approved solutions of similar tickets; empty once this ticket is resolved. */
  past_solutions: { id: number; number: string; reason: string }[]
  resolved_by: TeamPerson | null
  messages: TicketMessage[]
  history: TicketHistory[]
  assignable: TeamPerson[]
  helper_candidates: TeamPerson[]
  hand_over_to: TeamPerson[]
  move_teams: { id: number; name: string }[]
  actions: TicketActions
}
export interface TicketList {
  items: Ticket[]
  total: number
}
/** GET /tickets/options (buildings and system_types as in /teams/options). */
export interface TicketOptions {
  /** can_direct: may set who does the ticket and by when; members is empty otherwise. */
  teams: { id: number; name: string; can_direct: boolean; members: TeamPerson[] }[]
  buildings: { building_id: number; building_code: string | null; name: string | null; any_system: boolean }[]
  system_types: { code: string }[]
}
export interface TicketRequestBody {
  title: string
  building_id: number
  system_type_code: string | null
  equipment: string | null
  priority: TicketPriority
  team_id: number
  notes: string
  assignee_user_id?: number
  due_at?: string
}
