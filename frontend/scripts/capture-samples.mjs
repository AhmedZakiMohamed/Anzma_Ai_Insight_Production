#!/usr/bin/env node
// Read-only sample capture: GET-only, allowlisted, capped. Node 18+, built-in fetch, no dependencies.
// Credentials come from the EMAIL and PASSWORD environment variables only and are never printed or written.
// Output: contract/samples/real/<name>.json (redacted by default; raw responses are never written without --no-redact).
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const OUT_DIR = join(ROOT, 'contract', 'samples', 'real')
const MAX_REQUESTS = 40
const DELAY_MS = 200
const MAX_ITEMS = 5

const HELP = `Usage: node scripts/capture-samples.mjs [--dry-run] [--no-redact] [--help]

Captures real GET responses into contract/samples/real/ (read-only, max ${MAX_REQUESTS} requests, ${DELAY_MS} ms apart).
Env:   EMAIL, PASSWORD (required unless --dry-run), BASE_URL (default http://localhost:8000)
Flags: --dry-run    list the endpoints that WOULD be called; no network, no credentials needed
       --redact     replace emails, names, IPs, tokens and free-text audit details (default)
       --no-redact  write the raw response (only when you ask for it)
       --help       this text
Stops at the first 401/403 and never retries it.`

const args = new Set(process.argv.slice(2))
const known = new Set(['--help', '--dry-run', '--redact', '--no-redact'])
for (const a of args) if (!known.has(a)) { console.error(`Unknown flag: ${a}\n\n${HELP}`); process.exit(1) }
if (args.has('--help')) { console.log(HELP); process.exit(0) }
if (args.has('--redact') && args.has('--no-redact')) { console.error('Use only one of --redact / --no-redact.'); process.exit(1) }
const REDACT = !args.has('--no-redact')
const DRY = args.has('--dry-run')

// Hard-coded allowlist: OpenAPI path template -> query parameters we send. Every query key is also checked against contract/openapi.json.
// Freshness / liveness / data-gaps send only `limit` (declared by the new OpenAPI; liveness no longer declares system_type).
const PLAN = [
  { name: 'auth_me', path: '/auth/me' },
  { name: 'admin_users', path: '/admin/users', query: { limit: 20 }, role: 'users' },
  { name: 'admin_user', path: '/admin/users/{user_id}', needs: 'userId' },
  { name: 'admin_user_access', path: '/admin/users/{user_id}/access', needs: 'userId' },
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
]
if (PLAN.length + 1 > MAX_REQUESTS) throw new Error('plan exceeds the request cap')

const fmt = (p) => `${p.path}${p.query ? `?${new URLSearchParams(p.query)}` : ''}`

if (DRY) {
  console.log(`DRY RUN: no request is sent. Redaction: ${REDACT ? 'ON' : 'OFF'}. Output: ${OUT_DIR}`)
  console.log(`  POST /auth/login   (EMAIL / PASSWORD from the environment; cookie kept in memory only)`)
  for (const p of PLAN) console.log(`  GET  ${fmt(p).replace('{user_id}', '{first user_id}')}  ->  ${p.name}.json`)
  console.log(`${PLAN.length + 1} requests, cap ${MAX_REQUESTS}.`)
  process.exit(0)
}

const BASE_URL = (process.env.BASE_URL || 'http://localhost:8000').replace(/\/+$/, '')
if (!/^https?:\/\//.test(BASE_URL)) { console.error('BASE_URL must start with http:// or https://'); process.exit(1) }
const { EMAIL, PASSWORD } = process.env
if (!EMAIL || !PASSWORD) { console.error('Set EMAIL and PASSWORD in the environment (see docs/progress.md).'); process.exit(1) }

// ---- guarded GET ----
const spec = JSON.parse(await readFile(join(ROOT, 'contract', 'openapi.json'), 'utf8'))
let sent = 0
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let cookie = ''

function assertAllowed(method, plan) {
  if (method !== 'GET') throw new Error(`Refused: ${method} is not allowed (GET only).`)
  if (!PLAN.includes(plan)) throw new Error('Refused: endpoint is not in the allowlist.')
  const declared = spec.paths?.[plan.path]?.get?.parameters?.filter((p) => p.in === 'query').map((p) => p.name)
  if (!spec.paths?.[plan.path]?.get) throw new Error(`Refused: GET ${plan.path} is not in contract/openapi.json.`)
  for (const k of Object.keys(plan.query ?? {})) {
    if (!declared.includes(k)) throw new Error(`Refused: query parameter "${k}" is not declared for ${plan.path}.`)
  }
}

async function guardedGet(plan, ids) {
  assertAllowed('GET', plan)
  if (sent >= MAX_REQUESTS) throw new Error('Request cap reached.')
  let path = plan.path
  if (plan.needs) path = path.replace('{user_id}', encodeURIComponent(String(ids[plan.needs])))
  const url = `${BASE_URL}${path}${plan.query ? `?${new URLSearchParams(plan.query)}` : ''}`
  if (sent > 0) await sleep(DELAY_MS)
  sent++
  const res = await fetch(url, { method: 'GET', headers: { accept: 'application/json', cookie }, redirect: 'manual' })
  return res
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
function truncate(node, meta, path = '') {
  if (Array.isArray(node)) {
    if (node.length > MAX_ITEMS) meta[path || '(root)'] = { total: node.length, kept: MAX_ITEMS }
    return node.slice(0, MAX_ITEMS).map((v, i) => truncate(v, meta, `${path}[${i}]`.replace(/\[\d+\]$/, '[]')))
  }
  if (node && typeof node === 'object') {
    return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, truncate(v, meta, path ? `${path}.${k}` : k)]))
  }
  return node
}

function makeRedactor() {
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

  function walk(node, key = '', inDetail = false) {
    if (Array.isArray(node)) return node.map((v) => walk(v, key, inDetail))
    if (node && typeof node === 'object') {
      const out = {}
      for (const [k, v] of Object.entries(node)) {
        if (k === '_meta') { out[k] = v; continue }
        out[k] = walk(v, k, inDetail || k === 'detail' || k === 'details')
      }
      return out
    }
    if (typeof node !== 'string') return node // numbers, booleans, null: kept
    if (SECRET_KEY.test(key)) return '<redacted-secret>'
    if (EMAIL_KEY.test(key)) return email(node)
    if (NAME_KEY.test(key)) return name(node)
    if (IP_KEY.test(key)) return ip(node)
    if (inDetail) return stable('text', node, (n) => `text ${n}`) // free-text audit details; keys and non-strings stay
    if (/token=|#token|Bearer\s/i.test(node) || TOKENISH.test(node)) return '<redacted-token>'
    return node.replace(EMAIL_RE, (m) => email(m)).replace(IPV6_RE, (m) => ip(m)).replace(IPV4_RE, (m) => ip(m))
  }
  return (data) => walk(data)
}

// ---- run ----
const summary = []
const ids = {}
const redact = makeRedactor()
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
  if (plan.needs && ids[plan.needs] === undefined) {
    summary.push({ endpoint: fmt(plan), status: 'skipped', note: `no ${plan.needs} from an earlier response` })
    continue
  }
  let res
  try { res = await guardedGet(plan, ids) } catch (e) { summary.push({ endpoint: fmt(plan), status: 'error', note: e.message }); continue }
  const endpoint = fmt(plan)
  if (res.status === 401 || res.status === 403) {
    summary.push({ endpoint, status: res.status, note: 'auth failure: stopping, not retried' })
    await res.body?.cancel()
    stopped = true
    break
  }
  if (!res.ok) {
    // The body is not written or printed (it may contain data); only the status and the error code, if any.
    let code = ''
    try { code = (await res.json())?.detail?.code ?? '' } catch { /* not JSON */ }
    summary.push({ endpoint, status: res.status, note: code ? `error code ${code}` : 'non-2xx' })
    continue
  }
  let data
  try { data = await res.json() } catch { summary.push({ endpoint, status: res.status, note: 'response is not JSON' }); continue }

  if (plan.role === 'users') ids.userId = data?.items?.[0]?.user_id
  const info = describe(data)
  const meta = {}
  let out = truncate(data, meta)
  if (Array.isArray(out)) out = { items: out }
  if (REDACT) out = redact(out)
  out = { ...out, _meta: { endpoint, http_status: res.status, redacted: REDACT, truncated_arrays: meta } }
  await writeFile(join(OUT_DIR, `${plan.name}.json`), `${JSON.stringify(out, null, 2)}\n`)
  summary.push({ endpoint, status: res.status, ...info, file: `${plan.name}.json` })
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
