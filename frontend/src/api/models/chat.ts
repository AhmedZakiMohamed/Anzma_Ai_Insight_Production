// Raw shapes of GET /chat/questions and POST /chat (contract/samples/chat_questions.json, chat_reply.json).
import type { TicketPriority } from './tickets.ts'

/** Values for the request form; null = the user chooses. Written by hand: NOT sample-verified and not in openapi.json yet. */
export interface RawRequestDraft {
  title: string
  building_id: number | null
  system_type_code: string | null
  equipment: string | null
  priority: TicketPriority
  team_id: number | null
  notes: string
}

export interface RawChatQuestions {
  questions: string[]
  extra: string[]
  /** Informational only; the meaning of each intent is not documented. */
  intents: string[]
}

export interface RawChatRequest {
  message: string
  building_code?: string
  hours?: number
  /** Opaque: sent back exactly as the previous reply returned it. */
  session_state?: Record<string, unknown> | null
  /** At most 12 items, each content <= 800 chars (server also truncates). */
  history?: { role: 'user' | 'assistant'; content: string }[]
}

export interface RawChatReply {
  answer: string
  language: string
  /** Informational (e.g. "DATABASE"), not an enum. */
  source: string
  grounding: { passed: boolean; /** OPTIONAL: verified | general | clarification | fallback (older replies omit it). */ mode?: string }
  sources: { ref: string; text: string }[]
  data_sufficient: boolean
  /** OpenAPI: { hours } | null. Null in the Phase 2 sample. */
  window: { hours: number } | null
  /** OPTIONAL: absent from the Phase 2 sample (OpenAPI count?: integer). */
  count?: number | null
  /** OPTIONAL: absent from the Phase 2 sample. Inner shape unknown: preserved as returned. */
  session_state?: Record<string, unknown> | null
  /** OPTIONAL, analytics path only: limitations of the deterministic result, in the language of the service. */
  limitations?: string[]
  /** OPTIONAL, analytics path only. Null = the service has no reliable data timestamp. */
  data_as_of?: string | null
  /** OPTIONAL: MODEL_TOOL | DETERMINISTIC_FALLBACK (informational, not an enum). */
  tool_routing?: string
  /** OPTIONAL, analytics path only: the POST /api/v1/analytics/execute envelope. Only status/completeness/total_rows are read. */
  result?: Record<string, unknown>
  /** OPTIONAL: the user asked for a new request ticket. Nothing is saved; the user submits the form. */
  request_draft?: RawRequestDraft
}
