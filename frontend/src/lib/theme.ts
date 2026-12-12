import { useEffect, useSyncExternalStore } from 'react'

/** The user's choice. `system` follows the OS and is stored as "no value". */
export type ThemeMode = 'light' | 'dark' | 'system'
/** What is actually shown. */
export type Theme = 'light' | 'dark'
const KEY = 'anzma_theme'
const query = () => window.matchMedia('(prefers-color-scheme: dark)')

function readMode(): ThemeMode {
  try {
    const saved = localStorage.getItem(KEY)
    return saved === 'light' || saved === 'dark' ? saved : 'system'
  } catch {
    return 'system'
  }
}

function resolve(mode: ThemeMode): Theme {
  return mode === 'system' ? (query().matches ? 'dark' : 'light') : mode
}

// One module-level store, so every consumer (ThemeToggle, Appearance panel, toaster, appearance overrides) sees the same mode.
let mode = readMode()
let resolved = resolve(mode)
const listeners = new Set<() => void>()

export function applyTheme(theme: Theme) {
  document.documentElement.classList.toggle('dark', theme === 'dark')
  document.documentElement.style.colorScheme = theme
}

function emit() {
  const next = resolve(mode)
  resolved = next
  applyTheme(next)
  listeners.forEach((l) => l())
}

query().addEventListener('change', () => { if (mode === 'system') emit() })

export function subscribeTheme(l: () => void) {
  listeners.add(l)
  return () => { listeners.delete(l) }
}
export const getResolvedTheme = (): Theme => resolved

export function setThemeMode(next: ThemeMode) {
  mode = next
  try {
    if (next === 'system') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, next)
  } catch { /* storage blocked: the choice lasts until reload */ }
  emit()
}

export function useTheme() {
  const m = useSyncExternalStore(subscribeTheme, () => mode)
  const theme = useSyncExternalStore(subscribeTheme, getResolvedTheme)
  useEffect(() => applyTheme(theme), [theme])
  return { mode: m, theme, setTheme: setThemeMode }
}
