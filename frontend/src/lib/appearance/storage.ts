import { normalizeHex } from './color.ts'
import { DEFAULT_APPEARANCE, generate, isDefaultAppearance, LEVELS, type Appearance, type Level } from './generate.ts'
import { PRESETS, type PresetId } from './presets.ts'

const PREFIX = 'anzma.appearance.v1:'
/** Remembers which user's record the pre-paint script in index.html should read. */
export const POINTER_KEY = PREFIX + 'user'
export const keyFor = (uid: string | null) => PREFIX + (uid ?? 'shared')

/** Returns a clean Appearance or null; anything malformed is ignored. */
export function parseAppearance(raw: unknown): Appearance | null {
  if (typeof raw !== 'object' || raw === null) return null
  const r = raw as { v?: unknown; accent?: { kind?: unknown; id?: unknown; hex?: unknown }; level?: unknown }
  if (r.v !== 1 || typeof r.accent !== 'object' || r.accent === null) return null
  const level = LEVELS.find((l) => l === r.level) as Level | undefined
  if (level === undefined) return null
  if (r.accent.kind === 'preset') {
    const p = PRESETS.find((x) => x.id === r.accent?.id)
    return p ? { accent: { kind: 'preset', id: p.id as PresetId }, level } : null
  }
  if (r.accent.kind === 'custom' && typeof r.accent.hex === 'string') {
    const hex = normalizeHex(r.accent.hex)
    return hex ? { accent: { kind: 'custom', hex }, level } : null
  }
  return null
}

export function readPointer(): string | null {
  try { return localStorage.getItem(POINTER_KEY) } catch { return null }
}
export function writePointer(uid: string) {
  try { localStorage.setItem(POINTER_KEY, uid) } catch { /* storage blocked */ }
}

export function readAppearance(key: string): Appearance | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? parseAppearance(JSON.parse(raw)) : null
  } catch {
    return null
  }
}

/** Saves, or removes the record when the value is the default. Returns false when storage is blocked.
 *  The record also carries the generated variables for both modes, so the pre-paint script needs no color math. */
export function writeAppearance(key: string, a: Appearance): boolean {
  try {
    if (isDefaultAppearance(a)) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify({ v: 1, accent: a.accent, level: a.level, css: { light: generate(a, 'light').vars, dark: generate(a, 'dark').vars } }))
    return true
  } catch {
    return false
  }
}

export const initialAppearance = (key: string): Appearance => readAppearance(key) ?? DEFAULT_APPEARANCE
