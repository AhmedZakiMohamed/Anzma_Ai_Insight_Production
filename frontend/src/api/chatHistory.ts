// Pure helpers for the chat wire contract and indicator logic (no React, no aliases: tested with node --test).
export interface HistoryItem { role: 'user' | 'assistant'; content: string }
type Turn = { role: 'operator'; text: string } | { role: 'assistant'; reply: { answer: string }; isMock: boolean }

export const HISTORY_MAX = 12
export const HISTORY_CHARS = 800

/** Last <=12 messages BEFORE the new one. Only complete real exchanges count: an unanswered question (failed or the one being sent now) and mock replies are left out. */
export function buildChatHistory(turns: readonly Turn[]): HistoryItem[] {
  const out: HistoryItem[] = []
  for (let i = 0; i + 1 < turns.length; i++) {
    const q = turns[i], a = turns[i + 1]
    if (q.role !== 'operator' || a.role !== 'assistant' || a.isMock || a.reply.answer.trim() === '') continue
    out.push({ role: 'user', content: q.text.slice(0, HISTORY_CHARS) }, { role: 'assistant', content: a.reply.answer.slice(0, HISTORY_CHARS) })
  }
  return out.slice(-HISTORY_MAX)
}

export type GroundingMode = 'verified' | 'general' | 'clarification' | 'fallback'
export type GroundingIndicator = 'passed' | 'failed' | 'general' | 'none'

/** general: neutral note, never a "grounded" badge. clarification: nothing. verified/fallback/absent: the grounding result as before. */
export function groundingIndicator(mode: string | null, passed: boolean): GroundingIndicator {
  if (mode === 'general') return 'general'
  if (mode === 'clarification') return 'none'
  return passed ? 'passed' : 'failed'
}
