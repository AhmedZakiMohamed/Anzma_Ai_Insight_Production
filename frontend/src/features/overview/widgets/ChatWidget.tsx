import { ChatPanel } from '@/components/chat/ChatPanel'
import type { WidgetProps } from '../widgets'

/** The same assistant as /chat. POST /chat takes building and hours but no system. */
export function ChatWidget({ filters }: WidgetProps) {
  return (
    <div className="h-96 md:h-full">
      <ChatPanel building={filters.building} hours={filters.hours} />
    </div>
  )
}
