import { useState } from 'react'
import { Outlet } from 'react-router'
import { useMe } from '@/api/hooks/useMe'
import { useModules } from '@/api/hooks/useModules'
import { SocketProvider } from '@/api/SocketProvider'
import { LiveAlertAnnouncer } from '@/components/alerts/LiveAlertAnnouncer'
import { TooltipProvider } from '@/components/ui/tooltip'
import { FirstRunSetup } from '@/features/setup/FirstRunSetup'
import { useAppearanceSync } from '@/lib/appearance/store'
import { t } from '@/lib/i18n'
import { SideRail } from './SideRail'
import { TopBar } from './TopBar'

const KEY = 'anzma_rail_collapsed'

export function AppShell() {
  const { isModuleEnabled } = useModules()
  useAppearanceSync(useMe().data?.user_id)
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(KEY) === '1')
  const toggle = () =>
    setCollapsed((c) => {
      localStorage.setItem(KEY, c ? '0' : '1')
      return !c
    })
  return (
    <SocketProvider>
    <TooltipProvider delayDuration={200}>
      {isModuleEnabled('alerts') && <LiveAlertAnnouncer />}
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:start-2 focus:top-2 focus:z-50 focus:rounded-sm focus:bg-surface focus:px-3 focus:py-2"
      >
        {t('app.skip')}
      </a>
      <div className="flex h-dvh">
        <SideRail collapsed={collapsed} onToggle={toggle} />
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar />
          <main id="main" className="flex-1 overflow-y-auto p-6">
            <FirstRunSetup />
            <Outlet />
          </main>
        </div>
      </div>
    </TooltipProvider>
    </SocketProvider>
  )
}
