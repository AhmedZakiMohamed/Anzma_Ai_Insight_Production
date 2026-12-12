import { useMutation, useQuery } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockChatQuestions, mockChatReply } from '@/mocks/chat'
import type { RawChatQuestions, RawChatReply } from '../models/chat'
import { request } from '../client'
import { keys } from '../keys'
import { chatSendToBody, normalizeChatQuestions, normalizeChatReply, type ChatSend } from '../normalize'

/** GET /chat/questions. */
export function useChatQuestions() {
  return useQuery({
    queryKey: keys.chat.questions,
    queryFn: async () =>
      normalizeChatQuestions(USE_MOCKS ? await mockChatQuestions() : await request<RawChatQuestions>('/chat/questions')),
  })
}

/** POST /chat. `isMock` marks a sample reply that does not answer the message. Errors are shown by the panel, not toasted. */
export function useSendChat() {
  return useMutation({
    mutationFn: async (send: ChatSend) => {
      const body = chatSendToBody(send)
      const raw = USE_MOCKS ? await mockChatReply(body) : await request<RawChatReply>('/chat', { method: 'POST', body })
      return { reply: normalizeChatReply(raw), isMock: USE_MOCKS }
    },
  })
}
