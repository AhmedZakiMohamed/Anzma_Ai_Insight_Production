import { useState } from 'react'
import { Link } from 'react-router'
import { usePermissions } from '@/api/hooks/usePermissions'
import type { RawRequestDraft } from '@/api/models/chat'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { Button } from '@/components/ui/button'
import { RequestDialog } from '@/features/tickets/RequestDialog'
import { draftFromChat } from '@/features/tickets/ticketLogic'
import { t } from '@/lib/i18n'

/** Opens the request form the assistant prepared. Only the form's own Create button saves anything, as on the Tickets page. */
export function RequestDraftAction({ draft }: { draft: RawRequestDraft }) {
  const [open, setOpen] = useState(false)
  const [created, setCreated] = useState<number>()
  const denied = usePermissions().denyReason('tickets.create')
  if (created !== undefined) {
    return <Link to={`/tickets?ticket=${created}`} className="block text-sm text-primary underline">{t('chat.request.created')}</Link>
  }
  return (
    <>
      <DisabledReason reason={denied}>
        <Button size="sm" disabled={!!denied} onClick={() => setOpen(true)}>{t('chat.request.open')}</Button>
      </DisabledReason>
      <RequestDialog open={open} initial={draftFromChat(draft)} onClose={() => setOpen(false)} onCreated={(id) => { setOpen(false); setCreated(id) }} />
    </>
  )
}
