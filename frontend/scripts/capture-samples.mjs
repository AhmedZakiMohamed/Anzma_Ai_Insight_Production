#!/usr/bin/env node
// Read-only sample capture: allowlisted GETs plus exactly two read-only POSTs (phase 2), capped. Node 18+, built-in fetch, no dependencies.
// Credentials come from the EMAIL and PASSWORD environment variables only and are never printed or written.
// Output: contract/samples/real/<name>.json (redacted by default; raw responses are never written without --no-redact).
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const OUT_DIR = join(ROOT, 'contract', 'samples', 'real')
const MAX_REQUESTS = 60
const DELAY_MS = 200
const MAX_ITEMS = 5
const MAX_STR = 200 // phase 2 chat/analytics: long strings are cut to this many characters
const HOURS = 6 // small window for the dashboard endpoints

const HELP = `Usage: node scripts/capture-samples.mjs [--phase1 | --all | --alerts-status] [--dry-run] [--no-redact] [--help]

Captures real responses into contract/samples/real/ (max ${MAX_REQUESTS} requests, ${DELAY_MS} ms apart).
Default (phase 2): incidents, alerts, dashboard, chat questions, plus exactly two read-only POSTs
(POST /chat, POST /api/v1/analytics/execute). Output files are named p2_<name>.json; phase 1 files are kept.
Env:   EMAIL, PASSWORD (required unless --dry-run), BASE_URL (default http://localhost:8000)
Flags: --phase1     run the earlier phase 1 plan only (admin, dashboard builder, freshness; GET only)
       --all        phase 1 and phase 2
       --alerts-status  only GET /alerts?status=OPEN, GET /alerts/{id} of the first open one, GET /alerts?status=ACKNOWLEDGED (files p2_alerts_open, p2_alert_open, p2_alerts_acknowledged)
       --dry-run    list the requests that WOULD be sent and self-test the guard; no network, no credentials needed
       --redact     replace emails, names, IPs, tokens, free text (default)
       --no-redact  write the raw response (only when you ask for it)
       --help       this text
Refused by the guard even if asked: POST /incidents/{id}/status, POST /alerts, /alerts/run, /alerts/{id}/explain,
/events, /api/v1/ingest/*, any PUT/PATCH/DELETE, any /admin path that is not allowlisted.
Stops at the first 401/403 and never retries it. A POST that answers 4xx records only status and error code.`

const args = new Set(process.argv.slice(2))
const known = new Set(['--help', '--dry-run', '--redact', '--no-redact', '--phase1', '--all', '--alerts-status'])
for (const a of args) if (!known.has(a)) { console.error(`Unknown flag: ${a}\n\n${HELP}`); process.exit(1) }
if (args.has('--help')) { console.log(HELP); process.exit(0) }
if (args.has('--redact') && args.has('--no-redact')) { console.error('Use only one of --redact / --no-redact.'); process.exit(1) }
if (args.has('--phase1') && args.has('--all')) { console.error('Use only one of --phase1 / --all.'); process.exit(1) }
const REDACT = !args.has('--no-redact')
const DRY = args.has('--dry-run')
const spec = JSON.parse(await readFile(join(ROOT, 'contract', 'openapi.json'), 'utf8'))

// Hard-coded allowlist. Every query key and body key is also checked against contract/openapi.json.
// Phase 1 (GET only). Freshness / liveness / data-gaps send only `limit`.
const PHASE1 = [
  { name: 'auth_me', path: '/auth/me' },
  { name: 'admin_users', path: '/admin/users', query: { limit: 20 }, role: 'users' },
  { name: 'admin_user', path: '/admin/users/{user_id}', params: { user_id: 'userId' }, needs: ['userId'] },
  { name: 'admin_user_access', path: '/admin/users/{user_id}/access', params: { user_id: 'userId' }, needs: ['userId'] },
  { name: 'admin_scope_options', path: '/admin/scope-options' },
  { name: 'admin_roles', path: '/admin/roles' },
  { name: 'admin_permissions', path: '/admin/permissions' },
  { name: 'admin_audit', path: '/admin/audit', query: { limit: 20 } },
  { name: 'dashboard_widgets', path: '/api/v1/dashboard/widgets' },
  { name: 'dashboard_layout', path: '/api/v1/dashboard/layout' },
  { name: 'dashboard_layout_default', path: '/api/v1/dashboard/layout/default' },
  { name: 'freshness', path: '/api/v1/freshness', query: { limit: 5 } },
  { name: 'sources_liveness', path: '/api/v1/sources/liveness', query: { limit: 5 } },
  { name: 'data_gaps', path: '/api/v1/data-gaps', query: { limit: 5 } },
].map((p) => ({ ...p, query: p.query && (() => p.query), method: 'GET', phase: 1, file: p.name }))

const day = (offset) => new Date(Date.now() + offset * 864e5).toISOString().slice(0, 10)
const enumFirst = (schemaName) => {
  const props = spec.components?.schemas?.[schemaName]?.properties ?? {}
  return Object.fromEntries(Object.entries(props).filter(([, v]) => Array.isArray(v.enum)).map(([k, v]) => [k, v.enum[0]]))
}
const drop = (o) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined))
const dash = (c) => drop({ hours: HOURS, system_type: c.systemCode, building: c.buildingCode })
// Phase 2. `needs`: ctx keys that must exist (derived from earlier responses) or the request is skipped.
const PHASE2 = [
  { name: 'incidents', path: '/incidents', capture: (d, c) => { c.incidentId = d?.incidents?.[0]?.id } },
  { name: 'incident', path: '/incidents/{incident_id}', params: { incident_id: 'incidentId' }, needs: ['incidentId'] },
  { name: 'incident_evidence', path: '/incidents/{incident_id}/evidence', params: { incident_id: 'incidentId' }, needs: ['incidentId'] },
  { name: 'alerts', path: '/alerts', query: () => ({ limit: 5 }), capture: (d, c) => { c.alertId = d?.items?.[0]?.id } },
  { name: 'alert', path: '/alerts/{alert_id}', params: { alert_id: 'alertId' }, needs: ['alertId'] },
  { name: 'dashboard_filters', path: '/dashboard/filters', capture: (d, c) => {
    const b = d?.buildings?.[0]
    c.buildingCode = b?.building_code; c.buildingId = b?.building_id; c.systemCode = d?.systems?.[0]?.code
    c.dataEnd = d?.data_end_exclusive; c.filtersOk = Array.isArray(d?.buildings) } },
  { name: 'dashboard_summary', path: '/dashboard/summary', needs: ['filtersOk'], query: (c) => {
    const end = new Date(c.dataEnd); const ok = !Number.isNaN(end.getTime()); const e = ok ? end : new Date()
    return drop({ system_type: c.systemCode, building_id: c.buildingId,
      start_time: new Date(e.getTime() - HOURS * 36e5).toISOString(), end_time: e.toISOString() }) } },
  { name: 'dashboard_overview', path: '/dashboard/overview', needs: ['filtersOk'], query: dash },
  { name: 'dashboard_trends', path: '/dashboard/trends', needs: ['filtersOk'], query: dash },
  { name: 'dashboard_equipment_health', path: '/dashboard/equipment-health', needs: ['filtersOk'], query: dash },
  { name: 'chat_questions', path: '/chat/questions', kind: 'text', capture: (d, c) => { c.question = d?.questions?.[0] } },
  // Read-only POST 1 of 2: the minimal ChatIn body (only `message` is required).
  { name: 'chat', method: 'POST', path: '/chat', kind: 'text', needs: ['question'], body: (c) => ({ message: c.question }) },
  // Read-only POST 2 of 2: first value of each enum in AnalyticsRequest, a window inside the last 7 days.
  // AnalyticsRequest has no system field, so only building_code (from /dashboard/filters) is sent.
  { name: 'analytics_execute', method: 'POST', path: '/api/v1/analytics/execute', kind: 'text', needs: ['filtersOk'],
    body: (c) => drop({ ...enumFirst('AnalyticsRequest'), start_date: day(-3), end_date: day(-1), building_code: c.buildingCode }) },
].map((p) => ({ method: 'GET', phase: 2, file: `p2_${p.name}`, ...p }))

// Alerts status vocabulary check: GET only, 3 requests.
const ALERTS_STATUS = [
  { name: 'alerts_open', path: '/alerts', query: () => ({ status: 'OPEN', limit: 5 }), capture: (d, c) => { c.openId = d?.items?.[0]?.id } },
  { name: 'alert_open', path: '/alerts/{alert_id}', params: { alert_id: 'openId' }, needs: ['openId'] },
  { name: 'alerts_acknowledged', path: '/alerts', query: () => ({ status: 'ACKNOWLEDGED', limit: 5 }) },
].map((p) => ({ method: 'GET', phase: 2, file: `p2_${p.name}`, ...p }))

const PLAN = args.has('--alerts-status') ? ALERTS_STATUS : args.has('--all') ? [...PHASE1, ...PHASE2] : args.has('--phase1') ? PHASE1 : PHASE2
if (PLAN.length + 1 > MAX_REQUESTS) throw new Error('plan exceeds the request cap')

// ---- guard: every request passes through here ----
const POST_ALLOWED = new Set(['/chat', '/api/v1/analytics/execute'])
const MAX_POSTS = 2
const ADMIN_ALLOWED = new Set(PHASE1.map((p) => p.path))
const FORBIDDEN = [
  ['POST', /^\/incidents\/[^/]+\/status\/?$/],
  ['POST', /^\/alerts\/?$/],
  ['POST', /^\/alerts\/run\/?$/],
  ['POST', /^\/alerts\/[^/]+\/explain\/?$/],
  ['*', /^\/events(\/|$)/],
  ['*', /^\/api\/v1\/ingest(\/|$)/],
]
let posts = 0

// `req` = { method, path (template or concrete), query, body }. Throws a Refused error; returns nothing.
function guard(req, plan) {
  const method = String(req.method).toUpperCase()
  if (method !== 'GET' && method !== 'POST') throw new Error(`Refused: ${method} is never allowed.`)
  const path = String(req.path).split('?')[0]
  for (const [m, re] of FORBIDDEN) if ((m === '*' || m === method) && re.test(path)) throw new Error(`Refused: ${method} ${path} is forbidden.`)
  if (/^\/admin(\/|$)/.test(path) && !(method === 'GET' && ADMIN_ALLOWED.has(plan?.path ?? ''))) throw new Error(`Refused: ${path} is under /admin and not allowlisted.`)
  if (!plan || !PLAN.includes(plan) || plan.method !== method) throw new Error('Refused: request is not in the allowlist.')
  if (method === 'POST') {
    if (!POST_ALLOWED.has(plan.path)) throw new Error(`Refused: POST ${plan.path} is not an allowed read-only POST.`)
    if (posts >= MAX_POSTS) throw new Error('Refused: POST limit (2) reached.')
  }
  const op = spec.paths?.[plan.path]?.[method.toLowerCase()]
  if (!op) throw new Error(`Refused: ${method} ${plan.path} is not in contract/openapi.json.`)
  const declared = (op.parameters ?? []).filter((p) => p.in === 'query').map((p) => p.name)
  for (const k of Object.keys(req.query ?? {})) if (!declared.includes(k)) throw new Error(`Refused: query parameter "${k}" is not declared for ${plan.path}.`)
  if (method === 'POST') {
    const ref = op.requestBody?.content?.['application/json']?.schema?.$ref?.split('/').pop()
    const sch = spec.components?.schemas?.[ref]
    if (!sch) throw new Error(`Refused: no request schema for POST ${plan.path}.`)
    for (const k of Object.keys(req.body ?? {})) if (!(k in (sch.properties ?? {}))) throw new Error(`Refused: body field "${k}" is not in ${ref}.`)
    for (const k of sch.required ?? []) if (req.body?.[k] === undefined) throw new Error(`Refused: required body field "${k}" is missing.`)
  }
}

const fmt = (p, q) => `${p.path}${q && Object.keys(q).length ? `?${new URLSearchParams(q)}` : ''}`
const fillPath = (p, ids) => p.path.replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(String(ids[p.params?.[k]])))

if (DRY) {
  const probes = [
    ['POST', '/incidents/1/status'], ['POST', '/alerts'], ['POST', '/alerts/run'], ['POST', '/alerts/7/explain'], ['POST', '/events'],
    ['GET', '/events'], ['POST', '/api/v1/ingest/batch'], ['GET', '/api/v1/ingest/x'], ['PUT', '/chat'], ['PATCH', '/alerts/1'],
    ['DELETE', '/incidents/1'], ['GET', '/admin/secret-thing'], ['POST', '/admin/users'],
  ]
  let refused = 0
  for (const [method, path] of probes) { try { guard({ method, path }, undefined) } catch (e) { if (/^Refused/.test(e.message)) refused++ } }
  console.log(`DRY RUN: no request is sent. Redaction: ${REDACT ? 'ON' : 'OFF'}. Output: ${OUT_DIR}`)
  console.log(`Guard self-test: ${refused}/${probes.length} forbidden probes refused.`)
  if (refused !== probes.length) { console.error('Guard self-test FAILED.'); process.exit(1) }
  console.log(`  POST /auth/login   (EMAIL / PASSWORD from the environment; cookie kept in memory only)`)
  const ph = new Proxy({}, { get: (_, k) => (k === 'filtersOk' ? true : k === 'dataEnd' ? new Date().toISOString() : `<${String(k)}>`) })
  for (const p of PLAN) {
    const q = p.query?.(ph)
    const where = decodeURIComponent(fmt({ path: fillPath(p, ph) }, q))
    const body = p.body ? `  body ${JSON.stringify(p.body(ph))}` : ''
    console.log(`  ${p.method.padEnd(4)} ${where}${body}  ->  ${p.file}.json`)
  }
  console.log(`${PLAN.length + 1} requests, cap ${MAX_REQUESTS}. POSTs: ${PLAN.filter((p) => p.method === 'POST').length} (max ${MAX_POSTS}).`)
  process.exit(0)
}

const BASE_URL = (process.env.BASE_URL || 'http://localhost:8000').replace(/\/+$/, '')
if (!/^https?:\/\//.test(BASE_URL)) { console.error('BASE_URL must start with http:// or https://'); process.exit(1) }
const { EMAIL, PASSWORD } = process.env
if (!EMAIL || !PASSWORD) { console.error('Set EMAIL and PASSWORD in the environment (see docs/progress.md).'); process.exit(1) }

let sent = 0
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let cookie = ''

async function guardedCall(plan, ids) {
  const query = plan.query?.(ids)
  const body = plan.body?.(ids)
  const path = fillPath(plan, ids)
  guard({ method: plan.method, path, query, body }, plan)
  if (sent >= MAX_REQUESTS) throw new Error('Request cap reached.')
  const url = `${BASE_URL}${fmt({ path }, query)}`
  if (sent > 0) await sleep(DELAY_MS)
  sent++
  if (plan.method === 'POST') posts++
  const headers = { accept: 'application/json', cookie }
  if (body) headers['content-type'] = 'application/json'
  const res = await fetch(url, { method: plan.method, headers, body: body ? JSON.stringify(body) : undefined, redirect: 'manual' })
  return { res, endpoint: fmt({ path }, query) }
}

async function login() {
  // The only non-GET call: a fixed login request. Credentials and Set-Cookie are never printed, logged or written.
  sent++
  const res = await fetch(`${BASE_URL}/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json' },
    body: JSON.stringify({ email: EMAIL, password: PASSWORD }),
    redirect: 'manual',
  })
  if (!res.ok) { console.error(`Login failed: HTTP ${res.status}. Stopping (no retry).`); process.exit(2) }
  const raw = typeof res.headers.getSetCookie === 'function' ? res.headers.getSetCookie() : [res.headers.get('set-cookie') ?? '']
  const pair = raw.join('\n').match(/anzma_session=[^;,\s]+/)
  if (!pair) { console.error('Login returned no session cookie. Stopping.'); process.exit(2) }
  cookie = pair[0]
  await res.body?.cancel()
}

// ---- truncate, then redact ----
function truncate(node, meta, path = '', maxStr = 0) {
  if (Array.isArray(node)) {
    if (node.length > MAX_ITEMS) meta[path || '(root)'] = { total: node.length, kept: MAX_ITEMS }
    return node.slice(0, MAX_ITEMS).map((v, i) => truncate(v, meta, `${path}[${i}]`.replace(/\[\d+\]$/, '[]'), maxStr))
  }
  if (node && typeof node === 'object') {
    return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, truncate(v, meta, path ? `${path}.${k}` : k, maxStr)]))
  }
  if (maxStr && typeof node === 'string' && node.length > maxStr) return `${node.slice(0, maxStr)}…`
  return node
}

function makeRedactor(freeText = true) {
  const maps = { email: new Map(), name: new Map(), ip: new Map(), text: new Map() }
  const stable = (kind, value, make) => {
    const m = maps[kind]
    if (!m.has(value)) m.set(value, make(m.size + 1))
    return m.get(value)
  }
  const EMAIL_RE = /[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g
  const IPV4_RE = /\b(?:\d{1,3}\.){3}\d{1,3}\b/g
  const IPV6_RE = /\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}\b/g
  const TOKENISH = /^[A-Za-z0-9_\-+/=.]{32,}$/
  const email = (v) => stable('email', v.toLowerCase(), (n) => `user${n}@example.test`)
  const ip = (v) => stable('ip', v, (n) => `192.0.2.${n}`)
  const name = (v) => stable('name', v, (n) => `Person ${n}`)
  const SECRET_KEY = /token|secret|password|invite_url|cookie|authorization|api_key|reset_url|link/i
  const EMAIL_KEY = /(^|_)email$/i
  const NAME_KEY = /^(display_name|actor_name|full_name|user_name|username)$/i
  const IP_KEY = /(^|_)ip(_address)?$/i
  // People and places, always placeholdered (string or whole object). Free text only where freeText is on (not chat answers / analytics results).
  const PERSON_KEY = /(^|_)(cardholder|employee|visitor|holder|person|operator|assignee|owner|actor|reporter|by|phone|address)(_name)?$/i
  const FREE_KEY = /^(message|description|note|notes|comment|comments|reason|title|summary|explanation|recommendation|location|text|body|remark|remarks)$/i

  function walk(node, key = '', inDetail = false) {
    if (Array.isArray(node)) return node.map((v) => walk(v, key, inDetail))
    if (node && typeof node === 'object') {
      const out = {}
      for (const [k, v] of Object.entries(node)) {
        if (k === '_meta') { out[k] = v; continue }
        out[k] = walk(v, k, inDetail || (freeText && (k === 'detail' || k === 'details')) || PERSON_KEY.test(k))
      }
      return out
    }
    if (typeof node !== 'string') return node // numbers, booleans, null: kept
    if (SECRET_KEY.test(key)) return '<redacted-secret>'
    if (EMAIL_KEY.test(key)) return email(node)
    if (NAME_KEY.test(key)) return name(node)
    if (IP_KEY.test(key)) return ip(node)
    if (PERSON_KEY.test(key) || (freeText && FREE_KEY.test(key))) return stable('text', node, (n) => `text ${n}`)
    if (inDetail) return stable('text', node, (n) => `text ${n}`) // free-text audit details; keys and non-strings stay
    if (/token=|#token|Bearer\s/i.test(node) || TOKENISH.test(node)) return '<redacted-token>'
    return node.replace(EMAIL_RE, (m) => email(m)).replace(IPV6_RE, (m) => ip(m)).replace(IPV4_RE, (m) => ip(m))
  }
  return (data) => walk(data)
}

// ---- run ----
const summary = []
const ids = {}
const redactFull = makeRedactor(true)
const redactKeepText = makeRedactor(false) // chat answers and analytics results keep their text (only emails, IPs, tokens, people keys)
let stopped = false
await mkdir(OUT_DIR, { recursive: true })
await login()

function describe(data) {
  if (Array.isArray(data)) return { keys: [], arrays: { '(root)': data.length } }
  if (!data || typeof data !== 'object') return { keys: [], arrays: {} }
  const arrays = {}
  for (const [k, v] of Object.entries(data)) if (Array.isArray(v)) arrays[k] = v.length
  return { keys: Object.keys(data), arrays }
}

for (const plan of PLAN) {
  const label = `${plan.method} ${fmt({ path: plan.path })}`
  const missing = (plan.needs ?? []).find((k) => !ids[k])
  if (missing) {
    summary.push({ endpoint: label, status: 'skipped', note: `no ${missing} from an earlier response` })
    continue
  }
  let call
  try { call = await guardedCall(plan, ids) } catch (e) { summary.push({ endpoint: label, status: 'error', note: e.message }); continue }
  const { res } = call
  const endpoint = `${plan.method} ${call.endpoint}`
  if (res.status === 401 || res.status === 403) {
    summary.push({ endpoint, status: res.status, note: 'auth failure: stopping, not retried' })
    await res.body?.cancel()
    stopped = true
    break
  }
  if (!res.ok) {
    // The body is not written or printed (it may contain data); only the status and the error code, if any. Never retried.
    let code = ''
    try { const j = await res.json(); code = typeof (j?.detail?.code ?? j?.code) === 'string' ? (j.detail?.code ?? j.code) : '' } catch { /* not JSON */ }
    summary.push({ endpoint, status: res.status, note: code ? `error code ${code}` : 'non-2xx' })
    continue
  }
  let data
  try { data = await res.json() } catch { summary.push({ endpoint, status: res.status, note: 'response is not JSON' }); continue }

  if (plan.role === 'users') ids.userId = data?.items?.[0]?.user_id
  plan.capture?.(data, ids)
  const keepText = plan.kind === 'text'
  const info = describe(data)
  const meta = {}
  let out = truncate(data, meta, '', keepText ? MAX_STR : 0)
  if (Array.isArray(out)) out = { items: out }
  if (REDACT) out = (keepText ? redactKeepText : redactFull)(out)
  out = { ...out, _meta: { endpoint, http_status: res.status, redacted: REDACT, truncated_arrays: meta, ...(keepText ? { max_string_chars: MAX_STR } : {}) } }
  await writeFile(join(OUT_DIR, `${plan.file}.json`), `${JSON.stringify(out, null, 2)}\n`)
  summary.push({ endpoint, status: res.status, ...info, file: `${plan.file}.json` })
}

console.log(`\nSummary (redaction ${REDACT ? 'ON' : 'OFF'}, ${sent} requests, output ${OUT_DIR})`)
for (const s of summary) {
  const arrays = s.arrays && Object.keys(s.arrays).length ? ` arrays: ${Object.entries(s.arrays).map(([k, n]) => `${k}=${n}`).join(', ')}` : ''
  const keys = s.keys?.length ? ` keys: ${s.keys.join(', ')}` : ''
  console.log(`  ${String(s.status).padEnd(7)} ${s.endpoint}${keys}${arrays}${s.note ? `  (${s.note})` : ''}`)
}
const bad = summary.filter((s) => s.status !== 200)
console.log(bad.length ? `\nNot OK (${bad.length}):\n${bad.map((s) => `  ${s.status} ${s.endpoint}${s.note ? ` - ${s.note}` : ''}`).join('\n')}` : '\nAll requests returned 200.')
process.exit(stopped ? 2 : 0)
