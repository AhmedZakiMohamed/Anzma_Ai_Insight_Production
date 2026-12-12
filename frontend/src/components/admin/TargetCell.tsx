import { Link } from 'react-router'
import type { AuditEntry } from '@/api/normalize'
import { tf } from '@/lib/i18n'
import { auditTargetLink, targetTypeLabel } from './auditText'

export function TargetCell({ entry }: { entry: AuditEntry }) {
  const href = auditTargetLink(entry)
  const text = <>{targetTypeLabel(entry.targetType)} <span dir="ltr">#{entry.targetId}</span></>
  if (!href) return <span>{text}</span>
  return (
    <Link
      to={href}
      onClick={(e) => e.stopPropagation()}
      aria-label={tf('audit.target.open', { type: targetTypeLabel(entry.targetType), id: entry.targetId })}
      className="rounded-sm text-primary underline-offset-2 hover:underline focus-visible:outline-offset-2"
    >
      {text}
    </Link>
  )
}
