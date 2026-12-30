import { PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { NavLink } from 'react-router'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { t } from '@/lib/i18n'
import { useModules } from '@/api/hooks/useModules'
import { useMe } from '@/api/hooks/useMe'
import { usePermissions } from '@/api/hooks/usePermissions'
import { navGroups, type NavItem } from './nav'

function RailLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  const Icon = item.icon
  const link = (
    <NavLink
      to={item.to}
      end={item.end}
      aria-label={collapsed ? t(item.label) : undefined}
      className={({ isActive }) =>
        cn(
          'flex h-9 items-center gap-3 rounded-sm border-s-[3px] px-3 text-sm',
          isActive
            ? 'border-primary bg-surface-2 font-medium text-text'
            : 'border-transparent text-muted hover:bg-surface-2 hover:text-text',
          collapsed && 'justify-center px-0',
        )
      }
    >
      <Icon className="size-4 shrink-0" aria-hidden />
      {!collapsed && <span className="truncate">{t(item.label)}</span>}
    </NavLink>
  )
  if (!collapsed) return link
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link}</TooltipTrigger>
      <TooltipContent side="right">{t(item.label)}</TooltipContent>
    </Tooltip>
  )
}

export function SideRail({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  const { isModuleEnabled } = useModules()
  const { can } = usePermissions()
  const roles = useMe().data?.roles ?? []
  const groups = navGroups
    .map((g) => ({ ...g, items: g.items.filter((i) => isModuleEnabled(i.module) && (!i.requiredPermission || can(i.requiredPermission))
      && !(i.hideForRole && roles.includes(i.hideForRole))) }))
    .filter((g) => g.items.length > 0)
  const Toggle = collapsed ? PanelLeftOpen : PanelLeftClose
  return (
    <aside
      className={cn(
        'flex shrink-0 flex-col border-e border-border bg-surface transition-[width] duration-150',
        collapsed ? 'w-14' : 'w-56',
      )}
    >
      <div className="flex h-12 items-center border-b border-border px-4">
        {!collapsed && <span className="truncate font-semibold">{t('app.name')}</span>}
      </div>
      <nav aria-label={t('nav.main')} className="flex-1 space-y-4 overflow-y-auto p-2">
        {groups.map((g) => (
          <div key={g.label} className="space-y-1">
            {!collapsed && <div className="px-3 pb-1 text-xs font-medium text-muted">{t(g.label)}</div>}
            {g.items.map((item) => (
              <RailLink key={item.to} item={item} collapsed={collapsed} />
            ))}
          </div>
        ))}
      </nav>
      <div className="border-t border-border p-2">
        <Button
          variant="ghost"
          size="icon"
          aria-label={collapsed ? t('nav.expand') : t('nav.collapse')}
          aria-expanded={!collapsed}
          onClick={onToggle}
          className="rtl:scale-x-[-1]"
        >
          <Toggle aria-hidden />
        </Button>
      </div>
    </aside>
  )
}
