// Checks of the pure ticket-screen helpers: npm run check:tickets
// NOT covered: React rendering and the real server.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Ticket } from '../src/api/models/tickets.ts'
import { canSend, draftFromChat, dueState, openTicket, requestBody, requestErrors, emptyRequest, resolveBlocked, soonestFirst } from '../src/features/tickets/ticketLogic.ts'

const due = '2027-01-01T12:00:00Z'
const at = (iso: string) => Date.parse(iso)
const ticket = (id: number, status: Ticket['status'], due_at = due) => ({ id, status, due_at }) as Ticket

test('before due the time is counted down; after due it is "late by"', () => {
  assert.deepEqual(dueState(due, null, at('2027-01-01T10:00:00Z')), { late: false, done: false, seconds: 7200 })
  assert.deepEqual(dueState(due, null, at('2027-01-01T13:30:00Z')), { late: true, done: false, seconds: 5400 })
})
test('a resolved ticket stops the clock at the resolve time', () => {
  assert.deepEqual(dueState(due, '2027-01-01T11:00:00Z', at('2027-02-01T00:00:00Z')), { late: false, done: true, seconds: 3600 })
  assert.equal(dueState(due, '2027-01-01T12:00:01Z', 0)?.late, true)
})
test('an unreadable due time gives no countdown', () => {
  assert.equal(dueState('', null, 0), null)
})
test('resolve needs a reason that is not blank', () => {
  assert.equal(canSend(''), false)
  assert.equal(canSend('  \n '), false)
  assert.equal(canSend('Reset the breaker'), true)
})
test('an incident links to its unresolved ticket, else to the latest one', () => {
  assert.equal(openTicket([ticket(1, 'resolved'), ticket(2, 'in_progress')])?.id, 2)
  assert.equal(openTicket([ticket(1, 'resolved')]), undefined)
})
test('direct resolve is blocked while a ticket is open, or while that is not yet known', () => {
  assert.equal(resolveBlocked({ pending: false, items: [ticket(2, 'new')] }), true)
  assert.equal(resolveBlocked({ pending: true }), true)
  assert.equal(resolveBlocked({ pending: false, items: [ticket(1, 'resolved')] }), false)
  // The lookup failed (e.g. no tickets.view): the server still refuses with 409.
  assert.equal(resolveBlocked({ pending: false }), false)
})
test('open tickets are ordered by due time', () => {
  assert.deepEqual(soonestFirst([ticket(1, 'new', '2027-01-02T00:00:00Z'), ticket(2, 'new')]).map((t) => t.id), [2, 1])
})
test('a request needs a title, a building and a team', () => {
  assert.deepEqual(Object.keys(requestErrors(emptyRequest())).sort(), ['building', 'team', 'title'])
})
test('a form prepared in the chat keeps its values and leaves the missing ones for the user', () => {
  const raw = { title: 'AC leaks', building_id: 3, system_type_code: 'HVAC', equipment: null, priority: 'urgent', team_id: null, notes: '' } as const
  const d = draftFromChat(raw)
  assert.deepEqual(d, { title: 'AC leaks', buildingId: '3', system: 'HVAC', equipment: '', priority: 'urgent', teamId: '', notes: '' })
  assert.deepEqual(Object.keys(requestErrors(d)), ['team'])
})
test('request body: ids as numbers, blank equipment and system as null', () => {
  assert.deepEqual(requestBody({ ...emptyRequest(), title: ' Door ', buildingId: '3', teamId: '4', equipment: '  ' }), {
    title: 'Door', building_id: 3, system_type_code: null, equipment: null, priority: 'normal', team_id: 4, notes: '',
  })
})
