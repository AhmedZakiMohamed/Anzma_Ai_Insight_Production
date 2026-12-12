import { Link } from 'react-router'
import type { AuditEntry } from '@/api/normalize'
import { tf } from '@/lib/i18n'
import { auditTargetLink, targetTypeLabel } from './auditText'

const NUMERIC_TARGETS = ['user', 'role']

/** `wrap`: show the whole id (drawer). Otherwise long ids (API endpoint paths) are cut to one line, full text in the tooltip. */
export function TargetCell({ entry, wrap }: { entry: AuditEntry; wrap?: boolean }) {
  const href = auditTargetLink(entry)
  const id = NUMERIC_TARGETS.includes(entry.targetType) ? `#${entry.targetId}` : entry.targetId
  const text = (
    <>
      {targetTypeLabel(entry.targetType)}{' '}
      <span dir="ltr" className={wrap ? 'break-all' : undefined}>{id}</span>
    </>
  )
  const cls = wrap ? 'break-words' : 'block max-w-56 truncate lg:max-w-80'
  const title = `${entry.targetType} ${entry.targetId}`
  if (!href) return <span className={cls} title={title}>{text}</span>
  return (
    <Link
      to={href}
      onClick={(e) => e.stopPropagation()}
      title={title}
      aria-label={tf('audit.target.open', { type: targetTypeLabel(entry.targetType), id: entry.targetId })}
      className={`${cls} rounded-sm text-primary underline-offset-2 hover:underline focus-visible:outline-offset-2`}
    >
      {text}
    </Link>
  )
}
