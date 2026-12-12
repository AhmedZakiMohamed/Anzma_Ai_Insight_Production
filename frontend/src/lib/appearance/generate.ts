// Appearance generator: (accent, brightness, mode) -> CSS variable overrides. Pure; the only place besides presets.ts with hex values.
// Overridable: neutral surfaces, text, primary (also the focus ring, which is var(--primary)), primary-fg.
// Never overridden: critical, warning, info, ok, stale, offline (and their -bg), chart series, shadows, radii.
import { clamp, contrast, fromOklch, normalizeHex, toOklch } from './color.ts'
import { DEFAULT_PRESET, presetHex, type PresetId } from './presets.ts'

export type Mode = 'light' | 'dark'
export type Level = -2 | -1 | 0 | 1 | 2
export const LEVELS: readonly Level[] = [-2, -1, 0, 1, 2]
export type Accent = { kind: 'preset'; id: PresetId } | { kind: 'custom'; hex: string }
export interface Appearance { accent: Accent; level: Level }
export interface Generated { vars: Record<string, string>; adjusted: boolean }

export const DEFAULT_APPEARANCE: Appearance = { accent: { kind: 'preset', id: DEFAULT_PRESET }, level: 0 }
export const isDefaultAppearance = (a: Appearance) => a.level === 0 && a.accent.kind === 'preset' && a.accent.id === DEFAULT_PRESET

/** The only variable names this module may emit. */
export const OVERRIDABLE = ['--bg', '--surface', '--surface-2', '--border', '--border-strong', '--text', '--text-muted', '--primary', '--primary-fg'] as const

const SURFACES = ['--bg', '--surface', '--surface-2'] as const
const SHIFTED = [...SURFACES, '--border', '--border-strong'] as const
const MIN_TEXT = 4.5 // WCAG AA, also used for the focus ring/accent against surfaces (stricter than the 3:1 non-text rule)
const STEP = 0.025 // OKLCH lightness per brightness step; +-2 steps = +-0.05
const NEAR = 0.01

// Mirrors tokens.css. scripts/check-appearance.ts fails if these drift.
export const BASE: Record<Mode, Record<(typeof OVERRIDABLE)[number], string>> = {
  light: { '--bg': '#f3f5f7', '--surface': '#ffffff', '--surface-2': '#ebeef2', '--border': '#d5dbe2', '--border-strong': '#aeb8c4', '--text': '#16202b', '--text-muted': '#55616f', '--primary': '#0b6e75', '--primary-fg': '#ffffff' },
  dark: { '--bg': '#12171d', '--surface': '#1a2129', '--surface-2': '#222b35', '--border': '#2f3a46', '--border-strong': '#4a5766', '--text': '#e6ebf0', '--text-muted': '#9aa7b5', '--primary': '#3fb6bd', '--primary-fg': '#0b1a1c' },
}
/** Severity/status foregrounds that sit on the surfaces; they cannot change, so the surfaces must stay compatible with them. */
export const STATUS_FG: Record<Mode, Record<string, string>> = {
  light: { '--critical': '#b42318', '--warning': '#8f5200', '--info': '#1d5fa8', '--ok': '#1b7a3e', '--stale': '#6b4fa3', '--offline': '#5b6573' },
  dark: { '--critical': '#ff8a80', '--warning': '#f2b35e', '--info': '#7db4f0', '--ok': '#6fd08f', '--stale': '#b9a4ea', '--offline': '#a3aebb' },
}
const FG_CHOICES = ['#ffffff', '#0b1a1c']

const worst = (fg: string, bgs: string[]) => Math.min(...bgs.map((b) => contrast(fg, b)))

function shifted(mode: Mode, shift: number): Record<string, string> {
  const out: Record<string, string> = {}
  for (const k of SHIFTED) {
    const o = toOklch(BASE[mode][k])
    out[k] = fromOklch(clamp(o.l + shift, 0.08, 1), o.c, o.h)
  }
  return out
}

/** Move lightness away from the surfaces (darker in light mode, lighter in dark) until `ok` passes. */
function nudge(mode: Mode, hex: string, ok: (h: string) => boolean): { hex: string; moved: boolean } {
  const o = toOklch(hex)
  const dir = mode === 'light' ? -1 : 1
  let l = o.l
  let out = hex
  let moved = false
  for (let i = 0; i < 100 && !ok(out); i++) {
    l = clamp(l + dir * NEAR, 0, 1)
    out = fromOklch(l, o.c, o.h)
    moved = true
  }
  return { hex: out, moved }
}

export function accentHex(a: Accent): string {
  return a.kind === 'preset' ? presetHex(a.id) : (normalizeHex(a.hex) ?? presetHex(DEFAULT_PRESET))
}

/** True when a custom accent is close to the red/orange/yellow or green status colors, so it could be mistaken for one. */
export function resemblesStatus(hex: string): boolean {
  const o = toOklch(hex)
  return o.c > 0.06 && ((o.h >= 15 && o.h <= 110) || (o.h >= 125 && o.h <= 170))
}

export function generate(a: Appearance, mode: Mode): Generated {
  const vars: Record<string, string> = {}
  let adjusted = false

  // 1. Surfaces: shift lightness; if a status color would stop being readable on them, back off toward the default.
  let shift = a.level * STEP
  const want = shift
  while (shift !== 0) {
    const s = shifted(mode, shift)
    if (Object.values(STATUS_FG[mode]).every((fg) => worst(fg, SURFACES.map((k) => s[k])) >= MIN_TEXT)) break
    shift = Math.abs(shift) < 0.001 ? 0 : shift * 0.9
  }
  if (shift !== want) adjusted = true
  const surf = shift === 0 ? {} : shifted(mode, shift)
  Object.assign(vars, surf)
  const bgs = SURFACES.map((k) => surf[k] ?? BASE[mode][k])

  // 2. Text: only moved when the new surfaces would drop it below AA.
  if (shift !== 0) {
    for (const k of ['--text', '--text-muted'] as const) {
      const r = nudge(mode, BASE[mode][k], (h) => worst(h, bgs) >= MIN_TEXT)
      if (r.moved) { vars[k] = r.hex; adjusted = true }
    }
  }

  // 3. Accent: AA against every surface (covers link-style text and the focus ring) and AA for the button text on it.
  if (!(a.accent.kind === 'preset' && a.accent.id === DEFAULT_PRESET)) {
    const o = toOklch(accentHex(a.accent))
    const start = fromOklch(mode === 'dark' ? Math.max(o.l, 0.72) : o.l, Math.min(o.c, 0.2), o.h)
    const fgFor = (h: string) => FG_CHOICES.reduce((best, f) => (contrast(f, h) > contrast(best, h) ? f : best))
    const r = nudge(mode, start, (h) => worst(h, bgs) >= MIN_TEXT && contrast(fgFor(h), h) >= MIN_TEXT)
    vars['--primary'] = r.hex
    vars['--primary-fg'] = fgFor(r.hex)
    if (r.moved) adjusted = true
  }
  return { vars, adjusted }
}
