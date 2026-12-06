import { Activity, Bell, Clock, LayoutDashboard, MessageSquare, Server, type LucideIcon } from 'lucide-react'
import type { MessageKey } from '@/lib/i18n'

export interface NavItem { to: string; label: MessageKey; icon: LucideIcon; end?: boolean }
export interface NavGroup { label: MessageKey; items: NavItem[] }

export const navGroups: NavGroup[] = [
  {
    label: 'nav.operate',
    items: [
      { to: '/', label: 'nav.overview', icon: LayoutDashboard, end: true },
      { to: '/alerts', label: 'nav.alerts', icon: Bell },
      { to: '/incidents', label: 'nav.incidents', icon: Activity },
    ],
  },
  {
    label: 'nav.assets',
    items: [
      { to: '/equipment', label: 'nav.equipment', icon: Server },
      { to: '/freshness', label: 'nav.freshness', icon: Clock },
    ],
  },
  { label: 'nav.assist', items: [{ to: '/chat', label: 'nav.chat', icon: MessageSquare }] },
]
