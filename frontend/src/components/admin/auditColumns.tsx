import type { AuditEntry } from '@/api/normalize'
import type { Column } from '@/components/data/DataTable'
import { formatDateTime } from '@/lib/format'
import { t } from '@/lib/i18n'
import { auditActionLabel } from './auditText'
import { TargetCell } from './TargetCell'

/** Newest first, as the server sends it. Append-only: no row actions. */
export const auditColumns: Column<AuditEntry>[] = [
  {
    key: 'time',
    header: t('audit.col.time'),
    cell: (e) => <time dateTime={e.occurredAt} dir="ltr" className="whitespace-nowrap">{formatDateTime(e.occurredAt)}</time>,
  },
  {
    key: 'action',
    primary: true,
    header: t('audit.col.action'),
    className: 'w-full max-w-0 min-w-52',
    cell: (e) => <span className="block truncate font-medium" title={e.action}>{auditActionLabel(e.action)}</span>,
  },
  { key: 'actor', header: t('audit.col.actor'), hideBelow: 'md', cell: (e) => e.actorEmail ?? <span className="text-muted">{t('audit.actor.none')}</span> },
  { key: 'target', header: t('audit.col.target'), cell: (e) => <TargetCell entry={e} /> },
  { key: 'ip', header: t('audit.col.ip'), hideBelow: 'lg', cell: (e) => <span dir="ltr">{e.sourceIp ?? t('common.dash')}</span> },
]
