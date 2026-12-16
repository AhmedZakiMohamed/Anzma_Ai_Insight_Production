// Mock chat (dev only, per-module switch: real by default; ?mock=<variant> or VITE_MOCK_MODULES=chat turns it on).
// Fixtures are copies of the real samples: chat_questions.json, chat_reply.json. A mock reply does NOT answer the operator's
// text; the UI labels it as a sample. Variants (reload after changing the URL):
//   error        -> 500 on both endpoints            slow        -> questions 3 s, answer 20 s (cancel it)
//   forbidden    -> 403 on both endpoints            empty       -> GET /chat/questions returns empty lists
//   unavailable  -> POST /chat 503 (data unavailable) rules      -> out-of-scope reply (RULES, insufficient)
//   long         -> long answer, long unbroken text, tables/code as plain text, many sources
//   arabic       -> Arabic answer (language "ar")    fallback    -> model-unavailable note, limitations, unknown data time
//   nulls        -> reply with optional fields missing/null
// Every default reply carries a `mock_turns` counter in session_state: it only grows when the previous state is sent back unchanged.
import { ApiError } from '@/api/errors'
import type { RawChatQuestions, RawChatReply, RawChatRequest } from '@/api/models/chat'
import { mockVariant } from './mode'
import questionsJson from './chat_questions.json'
import replyJson from './chat_reply.json'

/** Resolves after `ms`, or rejects with an AbortError as soon as the signal aborts (like a real fetch would). */
function delay(ms: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Aborted', 'AbortError'))
    const id = setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve() }, ms)
    const onAbort = () => { clearTimeout(id); reject(new DOMException('Aborted', 'AbortError')) }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

async function gate(what: string, slowMs: number, signal?: AbortSignal) {
  const mode = mockVariant()
  await delay(mode === 'slow' ? slowMs : 400, signal)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', `Mock error: the ${what} request failed.`)
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Mock: your account cannot use the assistant.')
  return mode
}

export async function mockChatQuestions(signal?: AbortSignal): Promise<RawChatQuestions> {
  const mode = await gate('chat questions', 3000, signal)
  const raw = questionsJson as unknown as RawChatQuestions
  return mode === 'empty' ? { ...raw, questions: [], extra: [] } : raw
}

const LONG_TEXT =
  'Long answer sample. ' + 'The air handler reported a sustained supply temperature above its configured threshold. '.repeat(8) +
  '\n\n| asset | metric | value |\n|---|---|---|\n| CRAC Unit 1 | temperature | 27.40 |\n| Air Handler 1 | temperature | 24.10 |\n\n' +
  'code: SELECT * FROM <script>alert(1)</script> -- shown as text, never run\n\n' +
  'unbroken: ' + 'A'.repeat(220)

export async function mockChatReply(body: RawChatRequest, signal?: AbortSignal): Promise<RawChatReply> {
  const mode = await gate('chat', 20_000, signal)
  if (mode === 'unavailable') throw new ApiError(503, 'CHAT_DATA_UNAVAILABLE', 'Database unavailable')
  const base = replyJson as unknown as RawChatReply
  const prev = body.session_state && typeof body.session_state === 'object' ? (body.session_state as { mock_turns?: unknown }).mock_turns : undefined
  const turns = (typeof prev === 'number' ? prev : 0) + 1
  const state = { ...(base.session_state ?? {}), mock_turns: turns }
  const received = body.session_state ? 'received' : 'not received'
  const stamp = `\n\n[mock turn ${turns}; previous session_state ${received}]`

  switch (mode) {
    case 'rules':
      return {
        answer: 'I can only answer questions about alerts, open incidents, offline cameras, temperature and humidity, door openings and offline devices.',
        language: 'en', source: 'RULES', grounding: { passed: false }, sources: [], data_sufficient: false, window: null,
        session_state: { last_assets: [] },
      }
    case 'long':
      return {
        ...base, answer: LONG_TEXT + stamp, session_state: state,
        sources: Array.from({ length: 12 }, (_, i) => ({ ref: `E${i + 1}`, text: `Core event_id=${100 + i}; source_event_id=ext-${i}; source=BMS-${'X'.repeat(60)}` })),
      }
    case 'arabic':
      return {
        ...base, language: 'ar', source: 'DATABASE', answer: 'هناك كاميرا واحدة غير متصلة حتى 2026-11-16: كاميرا غرفة التحكم.' + stamp, session_state: state,
        sources: [{ ref: 'Q1', text: 'أحداث حالة الكاميرات حتى 2026-11-16 — كاميرا واحدة غير متصلة' }],
      }
    case 'fallback':
      return {
        answer: 'In the Core records currently available, I found 0 explicit door-open events at or after 20:00 local time from 2026-11-01 through 2026-11-07. Upstream history completeness is unverified.' +
          '\n\nThe language model was unavailable; this answer was computed without it by the deterministic fallback.' + stamp,
        language: 'en', source: 'DETERMINISTIC_ANALYTICS', grounding: { passed: true }, sources: [], data_sufficient: false, window: null,
        limitations: ['Ingestion completeness for this period is not confirmed, so the result may be missing events.', 'No reliable data timestamp was available for this result.'],
        data_as_of: null, tool_routing: 'DETERMINISTIC_FALLBACK', session_state: state,
        result: { status: 'PARTIAL', completeness: 'UNKNOWN', total_rows: 0, truncated: false },
      }
    case 'nulls':
      return { answer: 'Reply with optional fields missing.' + stamp, language: 'en', source: 'DATABASE', grounding: { passed: true }, sources: null as unknown as [], data_sufficient: true, window: null, session_state: null }
    default:
      return { ...base, answer: base.answer + stamp, session_state: state }
  }
}
