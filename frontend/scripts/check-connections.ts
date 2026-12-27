// Checks of the pure connection-wizard logic (no framework): node --experimental-strip-types scripts/check-connections.ts
// NOT covered here: React rendering, the real server and any real building system.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as L from '../src/features/connections/connectionLogic.ts'
import type { ConnectionProfile, ProfileField } from '../src/api/models/bmsConnections.ts'

const f = (name: string, kind: ProfileField['kind'], group: ProfileField['group'], extra: Partial<ProfileField> = {}): ProfileField =>
  ({ name, label: name, kind, group, required: false, default: null, help: '', secret: false, min: null, max: null, placeholder: '', show_when: null, ...extra })
const profile = (id: string, fields: ProfileField[]): ConnectionProfile =>
  ({ profile_id: id, adapter_id: 'a', title: id, protocol: 'p', vendor: null, product: null, vendor_support: 'protocol-only', summary: '', authentication: [], limitations: [], fixed: {}, fields })
const ebo = profile('ebo-ews', [
  f('host', 'text', 'connection', { required: true }), f('port', 'number', 'connection', { required: true, default: 443, min: 1, max: 65535 }),
  f('username', 'text', 'authentication', { required: true }), f('password', 'password', 'authentication', { required: true, secret: true }),
  f('ca_file', 'text', 'security'), f('timeout', 'number', 'advanced', { default: 30, min: 1, max: 60 })])
const mqtt = profile('mqtt', [
  f('host', 'text', 'connection', { required: true }), f('tls', 'boolean', 'security', { default: true }),
  f('allow_cleartext', 'boolean', 'security', { default: false, show_when: { field: 'tls', equals: false } }),
  f('ca_file', 'text', 'security', { show_when: { field: 'tls', equals: true } }),
  f('username', 'text', 'authentication', { required: true }), f('password', 'password', 'authentication', { required: true, secret: true })])
const bacnet = profile('bacnet-ip', [f('device_addresses', 'text', 'connection', { required: true })])
const good = { host: 'ebo.site.test', port: 443, username: 'svc', password: 'pw' }
const v = (p: ConnectionProfile, vals: L.Values, editing = false, hasSecret = false) => L.validate(p, vals, { editing, hasSecret })

test('a complete EBO form is valid; each missing required field is named', () => {
  assert.deepEqual(v(ebo, good), {})
  assert.deepEqual(v(ebo, {}), { host: 'required', port: 'required', username: 'required', password: 'required' })
})
test('hosts: URLs, paths, spaces and never-valid addresses are refused', () => {
  for (const h of ['https://x.test', 'x.test/path', 'a b', '']) assert.ok(v(ebo, { ...good, host: h }).host, h)
  for (const h of ['127.0.0.1', '169.254.169.254', '0.0.0.0', '224.0.0.1', '255.255.255.255']) assert.equal(v(ebo, { ...good, host: h }).host, 'host_forbidden', h)
  for (const h of ['10.1.2.3', 'ebo.site.test', '192.168.1.24']) assert.equal(v(ebo, { ...good, host: h }).host, undefined, h)
})
test('numbers: type and range', () => {
  assert.equal(v(ebo, { ...good, port: 0 }).port, 'range')
  assert.equal(v(ebo, { ...good, port: 70000 }).port, 'range')
  assert.equal(v(ebo, { ...good, port: 'abc' }).port, 'number')
  assert.equal(v(ebo, { ...good, port: '8443' }).port, undefined)
  assert.equal(v(ebo, { ...good, timeout: 999 }).timeout, 'range')
})
test('CA reference is a plain file name only', () => {
  for (const c of ['../ca.pem', '/etc/ca.pem', 'dir/ca.pem', '.hidden']) assert.equal(v(ebo, { ...good, ca_file: c }).ca_file, 'ca_file', c)
  assert.equal(v(ebo, { ...good, ca_file: 'site-root-ca.pem' }).ca_file, undefined)
})
test('editing may leave the secret blank only when one is saved', () => {
  const { password: _p, ...rest } = good
  assert.equal(v(ebo, rest, true, true).password, undefined)
  assert.equal(v(ebo, rest, true, false).password, 'required')
  assert.equal(v(ebo, rest, false, true).password, 'required')
  assert.equal(v(ebo, { ...good, password: 'a\nb' }).password, 'secret')
})
test('MQTT: cleartext needs an acknowledgement; CA only applies with TLS; fields follow show_when', () => {
  const base = { host: 'b.test', username: 'u', password: 'p' }
  assert.deepEqual(v(mqtt, { ...base, tls: true }), {})
  assert.equal(v(mqtt, { ...base, tls: false }).allow_cleartext, 'cleartext_ack')
  assert.deepEqual(v(mqtt, { ...base, tls: false, allow_cleartext: true }), {})
  assert.equal(v(mqtt, { ...base, tls: false, allow_cleartext: true, ca_file: 'ca.pem' }).ca_file, 'ca_with_tls_off')
  assert.deepEqual(L.fieldsOf(mqtt, 'security', { tls: true }).map((x) => x.name), ['tls', 'ca_file', 'username', 'password'])
  assert.deepEqual(L.fieldsOf(mqtt, 'security', { tls: false }).map((x) => x.name), ['tls', 'allow_cleartext', 'username', 'password'])
  assert.deepEqual(L.fieldsOf(mqtt, 'security', {}).map((x) => x.name), ['tls', 'ca_file', 'username', 'password'])        // TLS defaults on
})
test('BACnet device addresses', () => {
  for (const a of ['10.1.1.1', '10.1.1.1, 10.1.1.2:47809']) assert.deepEqual(v(bacnet, { device_addresses: a }), {}, a)
  for (const a of ['10.1.1.1, 10.1.1.1', '10.1.1.1:99999', '10.1.1.1:x', '127.0.0.1', ',']) assert.ok(v(bacnet, { device_addresses: a }).device_addresses, a)
  assert.ok(v(bacnet, { device_addresses: Array.from({ length: 65 }, (_, i) => `10.0.0.${i + 1}`).join(',') }).device_addresses)
})
test('steps show only their groups, and the first invalid step is found', () => {
  assert.deepEqual(L.fieldsOf(ebo, 'connection', good).map((x) => x.name), ['host', 'port', 'timeout'])
  assert.deepEqual(L.fieldsOf(ebo, 'security', good).map((x) => x.name), ['username', 'password', 'ca_file'])
  const errs = v(ebo, { ...good, username: '' })
  assert.equal(L.firstInvalidStep(ebo, errs, good), 'security')
  assert.equal(L.firstInvalidStep(ebo, {}, good), null)
})
test('payload: trimmed, typed, blanks dropped, hidden fields omitted, secret kept verbatim', () => {
  assert.deepEqual(L.toPayload(ebo, { host: ' h.test ', port: '8443', username: ' u ', password: ' p ', ca_file: '' }), { host: 'h.test', port: 8443, username: 'u', password: ' p ' })
  assert.deepEqual(L.toPayload(mqtt, { host: 'b', tls: false, allow_cleartext: true, ca_file: 'ca.pem', username: 'u' }), { host: 'b', tls: false, allow_cleartext: true, username: 'u' })
})
test('initial values hold defaults and never a secret', () => {
  assert.deepEqual(L.initialValues(ebo), { port: 443, timeout: 30 })
})
test('stages: all eight in order, unknown or missing never shown as passed', () => {
  const stages = L.orderedStages({ stages: [{ id: 'tcp', status: 'passed', message: 'm', category: null, code: null, hint: null, details: {}, started_at: null, duration_ms: 1 },
    { id: 'tls', status: 'weird', message: '', category: null, code: null, hint: null, details: {}, started_at: null, duration_ms: null }] } as never)
  assert.deepEqual(stages.map((s) => s.id), [...L.STAGE_ORDER])
  assert.equal(stages.find((s) => s.id === 'tcp')?.status, 'passed')
  assert.equal(stages.find((s) => s.id === 'tls')?.status, 'not_run')
  assert.equal(stages.find((s) => s.id === 'dns')?.status, 'not_run')
  assert.ok(L.orderedStages(null).every((s) => s.status === 'not_run'))
  assert.ok(L.NOT_TESTED.includes('read_authorization'))
})
test('status tones separate every failure kind from success; details are scalar lines', () => {
  assert.equal(L.STATUS_TONE.connected, 'ok'); assert.equal(L.STATUS_TONE.connected_with_warnings, 'warning'); assert.equal(L.STATUS_TONE.untested, 'neutral')
  for (const s of ['connection_failed', 'authentication_failed', 'configuration_invalid', 'connection_lost'] as const) assert.equal(L.STATUS_TONE[s], 'critical')
  assert.ok(L.isConnected('connected') && L.isConnected('connected_with_warnings') && !L.isConnected('connection_lost'))
  assert.deepEqual(L.detailLines({ host: 'h', n: 3, nested: { a: 1 }, z: null }), ['host: h', 'n: 3', 'z: —'])
})
test('the success sentence is exactly the required text', () => {
  assert.equal(L.SUCCESS_MESSAGE, 'Connected successfully — Ready for Discovery integration.')
})
test('test action: hidden without permission, blocked when the server says so', () => {
  const c = { can_test: true } as never
  assert.equal(L.testAction(c, false), 'none'); assert.equal(L.testAction(c, true), 'test'); assert.equal(L.testAction({ can_test: false } as never, true), 'blocked')
})
