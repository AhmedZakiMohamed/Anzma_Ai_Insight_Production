import { Activity, Bell, ListChecks, LifeBuoy, ClipboardList, Clock, LayoutDashboard, LayoutGrid, FileBarChart, MessageSquare, Plug, ScrollText, Server, ShieldCheck, Ticket as TicketIcon, Users, UsersRound, Unplug, type LucideIcon } from 'lucide-react'
import type { MessageKey } from '@/lib/i18n'
import type { ModuleId } from '@/lib/modules'

/** `requiredPermission`: the item is hidden when /auth/me lacks it (shown while loading). The server stays the authority: pages still render ForbiddenState on 403. Add `connectors.test` to the connectors item when it exists. */
export interface NavItem { to: string; label: MessageKey; icon: LucideIcon; end?: boolean; requiredPermission?: string; module?: ModuleId; hideForRole?: string }
export interface NavGroup { label: MessageKey; items: NavItem[] }

export const navGroups: NavGroup[] = [
  {
    label: 'nav.operate',
    items: [
      { to: '/', label: 'nav.overview', icon: LayoutDashboard, end: true },
      { to: '/dashboards', label: 'nav.dashboards', icon: LayoutGrid, end: true },
      { to: '/alerts', label: 'nav.alerts', icon: Bell, module: 'alerts' },
      { to: '/incidents', label: 'nav.incidents', icon: Activity, module: 'incidents' },
      { to: '/analytics', label: 'nav.analytics', icon: FileBarChart, module: 'analytics' },
      { to: '/tickets/mine', label: 'nav.myTickets', icon: ClipboardList, requiredPermission: 'tickets.work', hideForRole: 'Administrator' },
    ],
  },
  {
    label: 'nav.assets',
    items: [
      { to: '/equipment', label: 'nav.equipment', icon: Server, module: 'equipment' },
      { to: '/device-problems', label: 'nav.deviceProblems', icon: Unplug, module: 'equipment' },
      { to: '/freshness', label: 'nav.freshness', icon: Clock, module: 'freshness' },
    ],
  },
  { label: 'nav.assist', items: [
    { to: '/chat', label: 'nav.chat', icon: MessageSquare, module: 'chat' },
    { to: '/support', label: 'nav.askAnzma', icon: LifeBuoy },
  ] },
  {
    label: 'nav.admin',
    items: [
      { to: '/admin/setup', label: 'nav.setup', icon: ListChecks, requiredPermission: 'teams.manage' },
      { to: '/tickets', label: 'nav.tickets', icon: TicketIcon, end: true, requiredPermission: 'tickets.manage' },
      { to: '/connections', label: 'nav.connections', icon: Plug, requiredPermission: 'sources.view' },
      { to: '/admin/users', label: 'nav.users', icon: Users, requiredPermission: 'users.manage' },
      { to: '/admin/roles', label: 'nav.roles', icon: ShieldCheck, requiredPermission: 'roles.manage' },
      { to: '/admin/teams', label: 'nav.teams', icon: UsersRound, requiredPermission: 'teams.manage' },
      { to: '/admin/audit', label: 'nav.audit', icon: ScrollText, requiredPermission: 'audit.view' },
    ],
  },
]
