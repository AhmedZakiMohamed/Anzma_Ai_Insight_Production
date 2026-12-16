import { useMutation, useQuery } from '@tanstack/react-query'
import { mockChatQuestions, mockChatReply } from '@/mocks/chat'
import { isMock } from '@/mocks/mode'
import type { RawChatQuestions, RawChatReply } from '../models/chat'
import { request } from '../client'
import { keys } from '../keys'
import { chatSendToBody, normalizeChatQuestions, normalizeChatReply, type ChatSend } from '../normalize'

/**
 * GET /chat/questions. Needs chat.use: pass `enabled=false` without it so no unauthorized request is made.
 * The query signal is passed through, so leaving the page cancels it.
 */
export function useChatQuestions(enabled = true) {
  const mock = isMock('chat')
  return useQuery({
    queryKey: keys.chat.questions(mock),
    enabled,
    queryFn: async ({ signal }) =>
      normalizeChatQuestions(mock ? await mockChatQuestions(signal) : await request<RawChatQuestions>('/chat/questions', { signal })),
  })
}

export interface ChatSendVars { send: ChatSend; signal: AbortSignal }

/**
 * POST /chat. No client timeout (answers can be slow); the caller cancels through `signal` (AbortController).
 * Mutations are never retried. `isMock` marks a sample reply that does not answer the message.
 * Errors are shown by the panel, not toasted.
 */
export function useSendChat() {
  return useMutation({
    retry: false,
    mutationFn: async ({ send, signal }: ChatSendVars) => {
      const body = chatSendToBody(send)
      const mock = isMock('chat')
      const raw = mock ? await mockChatReply(body, signal) : await request<RawChatReply>('/chat', { method: 'POST', body, signal })
      return { reply: normalizeChatReply(raw), isMock: mock }
    },
  })
}
