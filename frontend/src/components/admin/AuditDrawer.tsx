import type { ReactNode } from 'react'
import { Link } from 'react-router'
import type { AuditEntry } from '@/api/normalize'
import { EmptyState } from '@/components/states'
import { SafeValue } from '@/components/ui/SafeValue'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatDateTime } from '@/lib/format'
import { t } from '@/lib/i18n'
import { auditActionLabel } from './auditText'
import { TargetCell } from './TargetCell'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}

/** Read-only detail. Open state is the URL (?audit=ID). The API has no by-id endpoint, so the entry comes from the loaded page. */
export function AuditDrawer({ id, entry, settled, accessHidden, onShowAccess, onClose, onCloseFocus }: {
  id: number | undefined
  entry: AuditEntry | undefined
  /** The list has loaded, so a missing entry really is missing from it. */
  settled: boolean
  /** Access events are excluded from the list, so a missing entry may be one of them. */
  accessHidden?: boolean
  onShowAccess?: () => void
  onClose: () => void
  onCloseFocus?: () => boolean
}) {
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl">{entry ? auditActionLabel(entry.action) : t('audit.detail.title')}</SheetTitle>
          <SheetDescription>{t('audit.append')}</SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {entry && (
            <>
              <dl className="grid grid-cols-[7rem_1fr] gap-x-4 gap-y-1.5 text-sm">
                <Field label={t('audit.field.time')}><time dateTime={entry.occurredAt} dir="ltr">{formatDateTime(entry.occurredAt)}</time></Field>
                <Field label={t('audit.field.action')}>
                  {auditActionLabel(entry.action)}
                  <span className="ms-2 text-xs text-muted" dir="ltr">{entry.action}</span>
                </Field>
                <Field label={t('audit.field.actor')}>
                  {entry.actorEmail === null ? t('audit.actor.none') : entry.actorId === null ? entry.actorEmail : (
                    <Link to={`/admin/users?user=${entry.actorId}`} className="text-primary underline-offset-2 hover:underline focus-visible:outline-offset-2">{entry.actorEmail}</Link>
                  )}
                </Field>
                <Field label={t('audit.field.target')}><TargetCell entry={entry} wrap /></Field>
                <Field label={t('audit.field.ip')}><span dir="ltr">{entry.sourceIp ?? t('common.dash')}</span></Field>
                <Field label={t('audit.field.id')}><span dir="ltr">{entry.id}</span></Field>
              </dl>
              <hr className="border-border" />
              <section aria-label={t('audit.field.detail')} className="space-y-1.5">
                <h3 className="text-sm font-medium">{t('audit.field.detail')}</h3>
                <SafeValue value={entry.detail} />
              </section>
            </>
          )}
          {!entry && settled && (
            <EmptyState
              bare title={t('audit.detail.notFound.title')}
              body={accessHidden ? t('audit.detail.notFound.hidden') : t('audit.detail.notFound.body')}
              action={accessHidden && onShowAccess ? <Button variant="outline" size="sm" onClick={onShowAccess}>{t('audit.hidden.showAction')}</Button> : undefined}
            />
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
