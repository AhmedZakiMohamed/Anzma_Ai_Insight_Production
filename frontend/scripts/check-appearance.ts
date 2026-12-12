// Dev check for the appearance generator (no test framework): node --experimental-strip-types scripts/check-appearance.ts
import { readFileSync } from 'node:fs'
import { contrast } from '../src/lib/appearance/color.ts'
import { BASE, generate, LEVELS, OVERRIDABLE, STATUS_FG, type Mode } from '../src/lib/appearance/generate.ts'
import { PRESETS } from '../src/lib/appearance/presets.ts'

let failures = 0
const fail = (msg: string) => { failures++; console.error('FAIL', msg) }

// 1. BASE and STATUS_FG mirror tokens.css.
const css = readFileSync(new URL('../src/styles/tokens.css', import.meta.url), 'utf8')
const block = (sel: string) => css.split(sel + ' {')[1].split('}')[0]
const parse = (b: string) => Object.fromEntries([...b.matchAll(/(--[\w-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1], m[2]]))
const tokens: Record<Mode, Record<string, string>> = { light: parse(block(':root')), dark: parse(block('.dark')) }
for (const mode of ['light', 'dark'] as const) {
  for (const k of OVERRIDABLE) if (tokens[mode][k] !== BASE[mode][k]) fail(`${mode} ${k}: tokens.css ${tokens[mode][k]} vs BASE ${BASE[mode][k]}`)
  for (const [k, v] of Object.entries(STATUS_FG[mode])) if (tokens[mode][k] !== v) fail(`${mode} ${k}: tokens.css ${tokens[mode][k]} vs STATUS_FG ${v}`)
}

// 2. Every output passes AA, never touches meaning tokens, and the default emits nothing.
const hexes = [...PRESETS.map((p) => p.hex), '#ffff00', '#ffffff', '#000000', '#808080', '#ff0000', '#00ff00', '#0000ff', '#ff00ff', '#00ffff', '#123456']
for (let i = 0; i < 300; i++) hexes.push('#' + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, '0'))
let adjustedCount = 0
for (const mode of ['light', 'dark'] as const) {
  if (Object.keys(generate({ accent: { kind: 'preset', id: 'teal' }, level: 0 }, mode).vars).length) fail(`${mode}: default emits overrides`)
  for (const level of LEVELS) for (const hex of hexes) {
    const { vars, adjusted } = generate({ accent: { kind: 'custom', hex }, level }, mode)
    if (adjusted) adjustedCount++
    const v = (k: (typeof OVERRIDABLE)[number]) => vars[k] ?? BASE[mode][k]
    const tag = `${mode} level ${level} ${hex}`
    for (const k of Object.keys(vars)) if (!(OVERRIDABLE as readonly string[]).includes(k)) fail(`${tag}: emitted ${k}`)
    for (const s of ['--bg', '--surface', '--surface-2'] as const) {
      for (const t of ['--text', '--text-muted', '--primary'] as const) if (contrast(v(t), v(s)) < 4.5) fail(`${tag}: ${t} on ${s} = ${contrast(v(t), v(s)).toFixed(2)}`)
      for (const [name, fg] of Object.entries(STATUS_FG[mode])) if (contrast(fg, v(s)) < 4.5) fail(`${tag}: ${name} on ${s}`)
    }
    if (contrast(v('--primary-fg'), v('--primary')) < 4.5) fail(`${tag}: primary-fg on primary`)
  }
}
console.log(failures ? `${failures} failure(s)` : `appearance OK (${hexes.length} accents x 5 levels x 2 modes, ${adjustedCount} auto-adjusted)`)
process.exit(failures ? 1 : 0)
