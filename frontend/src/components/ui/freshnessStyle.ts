import { CircleHelp, Clock, Radio, WifiOff, type LucideIcon } from 'lucide-react'
import type { FreshnessState } from '@/api/normalize'

// Static class strings so Tailwind can see them. Colors come from tokens only (design-system section 2).
export const freshnessStyle: Record<FreshnessState, { icon: LucideIcon; dot: string; text: string; rail: string }> = {
  fresh: { icon: Radio, dot: 'bg-ok', text: 'text-ok', rail: 'bg-ok' },
  stale: { icon: Clock, dot: 'bg-stale', text: 'text-stale', rail: 'bg-stale' },
  missing: { icon: WifiOff, dot: 'bg-offline', text: 'text-offline', rail: 'bg-offline' },
  unknown: { icon: CircleHelp, dot: 'bg-offline', text: 'text-offline', rail: 'bg-offline' },
}
