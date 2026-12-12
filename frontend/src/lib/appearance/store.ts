import { useEffect, useSyncExternalStore } from 'react'
import { getResolvedTheme, subscribeTheme } from '../theme'
import { DEFAULT_APPEARANCE, generate, OVERRIDABLE, type Accent, type Appearance, type Level } from './generate.ts'
import { initialAppearance, keyFor, readPointer, writeAppearance, writePointer } from './storage.ts'

export interface AppearanceSnapshot {
  appearance: Appearance
  /** True when a choice had to be changed to keep text readable in the current mode. */
  adjusted: boolean
  /** False when storage is blocked: the choice applies until reload only. */
  persisted: boolean
}

let uid: string | null = readPointer()
let appearance: Appearance = initialAppearance(keyFor(uid))
let persisted = true
let snap: AppearanceSnapshot
const listeners = new Set<() => void>()

function commit() {
  const { vars, adjusted } = generate(appearance, getResolvedTheme())
  const style = document.documentElement.style
  for (const name of OVERRIDABLE) style.removeProperty(name)
  for (const [name, value] of Object.entries(vars)) style.setProperty(name, value)
  snap = { appearance, adjusted, persisted }
  listeners.forEach((l) => l())
}

function update(next: Appearance): AppearanceSnapshot {
  appearance = next
  persisted = writeAppearance(keyFor(uid), next)
  commit()
  return snap
}

export const setAccent = (accent: Accent) => update({ ...appearance, accent })
export const setLevel = (level: Level) => update({ ...appearance, level })
/** Accent and brightness only; the light/dark/system mode is untouched. */
export const resetAppearance = () => update(DEFAULT_APPEARANCE)

/** Each signed-in user gets their own record on this device. */
export function setAppearanceUser(id: number) {
  const next = String(id)
  if (next === uid) return
  uid = next
  writePointer(next)
  appearance = initialAppearance(keyFor(uid))
  persisted = true
  commit()
}

subscribeTheme(commit) // re-derive when the mode (or the OS preference) changes
commit()

export function useAppearance(): AppearanceSnapshot {
  return useSyncExternalStore((l) => { listeners.add(l); return () => { listeners.delete(l) } }, () => snap)
}

/** Mount once in the app shell: ties the stored appearance to the signed-in user. */
export function useAppearanceSync(userId: number | undefined) {
  useEffect(() => { if (userId !== undefined) setAppearanceUser(userId) }, [userId])
}
