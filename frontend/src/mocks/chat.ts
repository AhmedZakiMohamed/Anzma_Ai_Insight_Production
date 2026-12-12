// Mock chat (VITE_USE_MOCKS=true). Fixtures are copies of the real samples: chat_questions.json, chat_reply.json.
// Every message gets the SAME sample reply: it is not an answer to the operator's text, and the UI labels it as such.
// URL switch (reload after changing it): ?mock=error | slow | empty | forbidden
//   empty -> GET /chat/questions returns empty lists (the real shape); POST /chat is unaffected.
import { ApiError } from '@/api/errors'
import type { RawChatQuestions, RawChatReply, RawChatRequest } from '@/api/models/chat'
import questionsJson from './chat_questions.json'
import replyJson from './chat_reply.json'

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

async function gate(what: string) {
  const mode = new URLSearchParams(window.location.search).get('mock')
  await delay(mode === 'slow' ? 3000 : 400)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', `Mock error: the ${what} request failed.`)
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Mock: your account cannot use the assistant.')
  return mode
}

export async function mockChatQuestions(): Promise<RawChatQuestions> {
  const mode = await gate('chat questions')
  const raw = questionsJson as unknown as RawChatQuestions
  return mode === 'empty' ? { ...raw, questions: [], extra: [] } : raw
}

export async function mockChatReply(_body: RawChatRequest): Promise<RawChatReply> {
  await gate('chat')
  return replyJson as unknown as RawChatReply
}
