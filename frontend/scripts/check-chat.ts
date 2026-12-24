// Checks of the pure chat helpers (history building, grounding indicator): npm run check:chat
// NOT covered: React rendering and the real server.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { buildChatHistory, groundingIndicator, HISTORY_CHARS, HISTORY_MAX } from '../src/api/chatHistory.ts'

const q = (text: string) => ({ role: 'operator' as const, text })
const a = (answer: string, isMock = false) => ({ role: 'assistant' as const, reply: { answer }, isMock })

test('history maps operator/assistant to user/assistant and excludes the unanswered new message', () => {
  assert.deepEqual(buildChatHistory([q('hi'), a('hello'), q('new')]), [{ role: 'user', content: 'hi' }, { role: 'assistant', content: 'hello' }])
  assert.deepEqual(buildChatHistory([q('only new')]), [])
})
test('history is capped at 12 messages, oldest dropped first', () => {
  const turns = Array.from({ length: 10 }, (_, i) => [q(`q${i}`), a(`a${i}`)]).flat()
  const h = buildChatHistory([...turns, q('new')])
  assert.equal(h.length, HISTORY_MAX)
  assert.deepEqual(h[0], { role: 'user', content: 'q4' })
  assert.deepEqual(h.at(-1), { role: 'assistant', content: 'a9' })
})
test('each content is truncated to 800 chars', () => {
  const h = buildChatHistory([q('x'.repeat(2000)), a('y'.repeat(900))])
  assert.ok(h.every((m) => m.content.length === HISTORY_CHARS))
})
test('mock replies, empty answers and failed (unanswered) questions are excluded with their question', () => {
  const h = buildChatHistory([q('m'), a('sample', true), q('failed'), q('ok'), a('fine'), q('e'), a('  '), q('new')])
  assert.deepEqual(h, [{ role: 'user', content: 'ok' }, { role: 'assistant', content: 'fine' }])
})
test('grounding indicator: general is neutral, clarification silent, others follow passed', () => {
  assert.equal(groundingIndicator('general', true), 'general')
  assert.equal(groundingIndicator('general', false), 'general')
  assert.equal(groundingIndicator('clarification', true), 'none')
  assert.equal(groundingIndicator('verified', true), 'passed')
  assert.equal(groundingIndicator('fallback', true), 'passed')
  assert.equal(groundingIndicator('fallback', false), 'failed')
  assert.equal(groundingIndicator(null, true), 'passed')
  assert.equal(groundingIndicator(null, false), 'failed')
})
