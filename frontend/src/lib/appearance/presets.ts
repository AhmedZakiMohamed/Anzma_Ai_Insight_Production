// The 8 named accent presets. Hex values are allowed here and in generate.ts only.
// None is red, orange, yellow or green, so an accent is never read as a severity color.
export const PRESETS = [
  { id: 'teal', hex: '#0b6e75' },
  { id: 'cyan', hex: '#0a6f98' },
  { id: 'blue', hex: '#2b59c3' },
  { id: 'navy', hex: '#1f3f6e' },
  { id: 'indigo', hex: '#4b4bb8' },
  { id: 'violet', hex: '#7a45b0' },
  { id: 'magenta', hex: '#a1347f' },
  { id: 'slate', hex: '#4a6078' },
] as const

export type PresetId = (typeof PRESETS)[number]['id']
export const DEFAULT_PRESET: PresetId = 'teal'
export const presetHex = (id: PresetId): string => PRESETS.find((p) => p.id === id)!.hex
