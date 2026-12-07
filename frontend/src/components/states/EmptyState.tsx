import { Inbox, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { StateMessage } from './StateMessage'

export function EmptyState({ title, body, icon = Inbox, action, bare }: {
  title: string
  body?: string
  icon?: LucideIcon
  action?: ReactNode
  bare?: boolean
}) {
  return <StateMessage icon={icon} title={title} body={body} action={action} role="status" bare={bare} />
}
