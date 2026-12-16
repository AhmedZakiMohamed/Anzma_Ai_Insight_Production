import { ChatPanel } from '@/components/chat/ChatPanel'
import { useDashboardParams } from '@/components/filters/useDashboardParams'
import { PageHeader } from '@/components/ui/PageHeader'
import { formatHours } from '@/lib/format'
import { t, tf } from '@/lib/i18n'

export function ChatPage() {
  const { filters } = useDashboardParams()
  const building = filters.building
  return (
    <div className="flex h-[calc(100dvh-8.5rem)] min-h-96 flex-col gap-4">
      <PageHeader
        title={t('page.chat.title')}
        mockModule="chat"
        subtitle={tf('chat.subtitle', {
          building: building ?? t('chat.scope.allBuildings'),
          window: tf('chat.scope.window', { hours: formatHours(filters.hours) }),
        })}
      />
      <div className="min-h-0 flex-1 overflow-clip rounded-lg border border-border bg-surface">
        <ChatPanel building={building} hours={filters.hours} />
      </div>
    </div>
  )
}
