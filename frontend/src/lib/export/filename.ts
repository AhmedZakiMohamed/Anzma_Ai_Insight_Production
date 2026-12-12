import type { ExportMeta } from './types'

const clean = (s: string) => s.toLowerCase().replace(/[^a-z0-9_.-]+/g, '-').replace(/^-+|-+$/g, '') || 'x'

/** `yyyymmdd-hhmm` in UTC. */
function utcCompact(iso: string): string {
  const d = new Date(iso)
  const s = Number.isNaN(d.getTime()) ? new Date().toISOString() : d.toISOString()
  return `${s.slice(0, 4)}${s.slice(5, 7)}${s.slice(8, 10)}-${s.slice(11, 13)}${s.slice(14, 16)}`
}

/** anzma-<analysis>_<building or all>_<start>_<end>_<UTC yyyymmdd-hhmm>.<ext>, limited to [a-z0-9_-.]. */
export function exportFileName(meta: ExportMeta, ext: string): string {
  const parts = [meta.analysis, meta.buildingCode ?? 'all', meta.windowStart, meta.windowEnd, utcCompact(meta.generatedAt)].map(clean)
  return `anzma-${parts.join('_')}.${clean(ext)}`
}
