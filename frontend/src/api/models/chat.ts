// Raw shapes of GET /chat/questions and POST /chat (contract/samples/chat_questions.json, chat_reply.json).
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
}

export interface RawChatReply {
  answer: string
  language: string
  /** Informational (e.g. "DATABASE"), not an enum. */
  source: string
  grounding: { passed: boolean }
  sources: { ref: string; text: string }[]
  data_sufficient: boolean
  /** Inner shape unknown. */
  window: unknown | null
  count: number | null
  /** Inner shape unknown: preserved as returned. */
  session_state: Record<string, unknown>
}
