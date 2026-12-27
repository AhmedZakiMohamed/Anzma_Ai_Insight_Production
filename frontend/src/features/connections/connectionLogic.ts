// Pure logic of the connection wizard: no React, no i18n, no `@/` imports, so `scripts/check-connections.ts` can run it with Node.
// The server is the authority (it re-validates and the connector runtime validates again); this only gives early, field-level feedback.
import type { BmsConnection, ConnectionProfile, ConnectionStatus, ConnectionTest, ProfileField, TestStage } from '../../api/models/bmsConnections.ts'

export type Values = Record<string, string | number | boolean>
export type Reason =
  | 'required' | 'number' | 'range' | 'host' | 'host_forbidden' | 'ca_file' | 'address' | 'port' | 'plain_text' | 'secret'
  | 'cleartext_ack' | 'cleartext_with_tls' | 'ca_with_tls_off' | 'name' | 'server'
export type Errors = Record<string, Reason>

export const STEPS = ['connector', 'identity', 'connection', 'security', 'review'] as const
export type Step = (typeof STEPS)[number]
/** Which profile field groups each step shows. */
export const STEP_GROUPS: Record<Step, ProfileField['group'][]> = { connector: [], identity: [], connection: ['connection', 'advanced'], security: ['authentication', 'security'], review: [] }

export const STAGE_ORDER = ['configuration', 'destination', 'dns', 'tcp', 'tls', 'authentication', 'protocol', 'read_service'] as const
/** Not tested by any connector today: shown as such, never as passed. */
export const NOT_TESTED = ['read_authorization'] as const

export function isVisible(field: ProfileField, values: Values): boolean {
  if (!field.show_when) return true
  const current = values[field.show_when.field]
  return (current === undefined ? profileDefault(field) : current) === field.show_when.equals
}
// `show_when` refers to another field's value; a missing value means that field's default.
let defaultsFor: Record<string, ProfileField['default']> = {}
function profileDefault(f: ProfileField) { return defaultsFor[f.show_when?.field ?? ''] ?? null }

export function initialValues(profile: ConnectionProfile): Values {
  defaultsFor = Object.fromEntries(profile.fields.map((f) => [f.name, f.default]))
  const out: Values = {}
  for (const f of profile.fields) if (!f.secret && f.default !== null) out[f.name] = f.default
  return out
}

export function fieldsOf(profile: ConnectionProfile, step: Step, values: Values): ProfileField[] {
  defaultsFor = Object.fromEntries(profile.fields.map((f) => [f.name, f.default]))
  return profile.fields.filter((f) => STEP_GROUPS[step].includes(f.group) && isVisible(f, values))
}

const HOST = /^[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?$/
const CA_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/
const hasControl = (s: string) => Array.from(s).some((c) => { const n = c.codePointAt(0) ?? 0; return n < 32 || n === 127 })

/** Addresses that can never be a building system (loopback, link-local, unspecified, multicast, broadcast). */
export function forbiddenAddress(host: string): boolean {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host)
  if (!m) return false
  const [a, b] = [Number(m[1]), Number(m[2])]
  return a === 127 || a === 0 || (a === 169 && b === 254) || (a >= 224)
}

export function hostReason(host: string): Reason | null {
  if (!HOST.test(host) || host.length > 253) return 'host'
  return forbiddenAddress(host) ? 'host_forbidden' : null
}

function numberOf(v: unknown): number | null {
  if (typeof v === 'boolean') return null
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN
  return Number.isFinite(n) ? n : null
}

/** Validates the values of every visible field of a profile. `editing` with a saved secret lets a blank secret mean "keep it". */
export function validate(profile: ConnectionProfile, values: Values, opts: { editing: boolean; hasSecret: boolean }): Errors {
  defaultsFor = Object.fromEntries(profile.fields.map((f) => [f.name, f.default]))
  const errors: Errors = {}
  const val = (n: string) => values[n]
  for (const f of profile.fields) {
    if (!isVisible(f, values)) continue
    const raw = val(f.name)
    const blank = raw === undefined || raw === null || raw === ''
    if (blank) {
      if (f.required && f.kind !== 'boolean' && !(f.secret && opts.editing && opts.hasSecret)) errors[f.name] = 'required'
      continue
    }
    if (f.kind === 'number') {
      const n = numberOf(raw)
      if (n === null) errors[f.name] = 'number'
      else if ((f.min !== null && n < f.min) || (f.max !== null && n > f.max)) errors[f.name] = 'range'
    } else if (f.kind === 'text' || f.kind === 'password') {
      const s = String(raw)
      if (f.secret ? s.length > 4096 || hasControl(s) : hasControl(s) || s.length > 1024) errors[f.name] = f.secret ? 'secret' : 'plain_text'
    }
  }
  const host = val('host')
  if (typeof host === 'string' && host !== '' && !errors.host) { const r = hostReason(host.trim()); if (r) errors.host = r }
  const ca = val('ca_file')
  if (typeof ca === 'string' && ca !== '' && !CA_NAME.test(ca.trim())) errors.ca_file = 'ca_file'
  if (profile.profile_id === 'bacnet-ip' && typeof val('device_addresses') === 'string' && !errors.device_addresses) {
    const parts = String(val('device_addresses')).split(',').map((p) => p.trim()).filter(Boolean)
    if (parts.length < 1 || parts.length > 64 || new Set(parts).size !== parts.length) errors.device_addresses = 'address'
    else for (const p of parts) {
      const [h, port] = p.split(':')
      if (!h || hostReason(h) || (port !== undefined && !(/^\d+$/.test(port) && Number(port) >= 1 && Number(port) <= 65535))) { errors.device_addresses = 'address'; break }
    }
  }
  if (profile.profile_id === 'mqtt') {
    const tls = val('tls') !== false
    if (!tls && val('allow_cleartext') !== true) errors.allow_cleartext = 'cleartext_ack'
    if (!tls && typeof ca === 'string' && ca !== '') errors.ca_file = 'ca_with_tls_off'
  }
  return errors
}

export function stepErrors(profile: ConnectionProfile, step: Step, errors: Errors, values: Values): Errors {
  const names = new Set(fieldsOf(profile, step, values).map((f) => f.name))
  return Object.fromEntries(Object.entries(errors).filter(([k]) => names.has(k)))
}

/** The first step (in order) whose fields have an error, or null. */
export function firstInvalidStep(profile: ConnectionProfile, errors: Errors, values: Values): Step | null {
  return STEPS.find((s) => Object.keys(stepErrors(profile, s, errors, values)).length > 0) ?? null
}

/** Body values for the API: trimmed text, numbers as numbers, blank optional values dropped. Secrets are included only when typed. */
export function toPayload(profile: ConnectionProfile, values: Values): Values {
  defaultsFor = Object.fromEntries(profile.fields.map((f) => [f.name, f.default]))
  const out: Values = {}
  for (const f of profile.fields) {
    if (!isVisible(f, values)) continue
    const raw = values[f.name]
    if (raw === undefined || raw === '') continue
    if (f.kind === 'number') { const n = numberOf(raw); if (n !== null) out[f.name] = n }
    else if (f.kind === 'boolean') out[f.name] = raw === true
    else out[f.name] = f.secret ? String(raw) : String(raw).trim()
  }
  return out
}

/** Maps the server's per-field messages onto fields (the message text is shown as given: it is fixed and never contains a value). */
export function serverFieldErrors(fields: Record<string, string> | undefined): Record<string, string> { return fields ?? {} }

// ----- state of a connection / stage -------------------------------------------------------------------------------------------------
export type Tone = 'ok' | 'warning' | 'critical' | 'neutral'
export const STATUS_TONE: Record<ConnectionStatus, Tone> = {
  untested: 'neutral', connected: 'ok', connected_with_warnings: 'warning', connection_failed: 'critical',
  authentication_failed: 'critical', configuration_invalid: 'critical', connection_lost: 'critical',
}
export const STAGE_TONE: Record<string, Tone> = { passed: 'ok', warning: 'warning', failed: 'critical', not_applicable: 'neutral', not_run: 'neutral' }
export const isConnected = (s: ConnectionStatus) => s === 'connected' || s === 'connected_with_warnings'

/** Every stage in order. A stage the server did not send is "not run"; an unknown status is shown as not run, never as passed. */
export function orderedStages(test: ConnectionTest | null): TestStage[] {
  const byId = new Map((test?.stages ?? []).map((s) => [s.id, s]))
  return STAGE_ORDER.map((id) => {
    const s = byId.get(id)
    const status = s && s.status in STAGE_TONE ? s.status : 'not_run'
    return s ? { ...s, status } : { id, status: 'not_run', message: '', category: null, code: null, hint: null, details: {}, started_at: null, duration_ms: null }
  })
}

/** Technical details as safe `key: value` lines (scalars only; nested values are not expanded). */
export function detailLines(details: Record<string, unknown>): string[] {
  return Object.entries(details).filter(([, v]) => v === null || ['string', 'number', 'boolean'].includes(typeof v)).slice(0, 12)
    .map(([k, v]) => `${k}: ${v === null ? '—' : String(v)}`)
}

export type Action = 'test' | 'blocked' | 'none'
/** Whether the Test button is offered. A blocked test explains itself (wrong credentials are never retried automatically). */
export function testAction(c: BmsConnection, canTest: boolean): Action {
  if (!canTest) return 'none'
  return c.can_test ? 'test' : 'blocked'
}

/** The exact sentence required after a successful test. */
export const SUCCESS_MESSAGE = 'Connected successfully — Ready for Discovery integration.'
