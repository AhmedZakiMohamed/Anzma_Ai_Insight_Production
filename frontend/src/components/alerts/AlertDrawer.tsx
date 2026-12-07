import type { ReactNode } from 'react'
import { useAlert } from '@/api/hooks/useAlert'
import { isForbidden } from '@/api/errors'
import type { AlertDetail } from '@/api/normalize'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { DetectionLabel } from '@/components/ui/DetectionLabel'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { Skeleton } from '@/components/ui/skeleton'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { StatusPill } from '@/components/ui/StatusPill'
import { t } from '@/lib/i18n'
import { EvidencePanel } from './EvidencePanel'

const FIELDS = 'grid grid-cols-[7rem_1fr] gap-x-4 gap-y-1.5 text-sm'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Body({ alert }: { alert: AlertDetail }) {
  return (
    <div className="space-y-5 px-4 pb-6">
      <p className="max-w-prose text-sm">{alert.summary}</p>
      <div>
        {/* Same fixed label column in both groups so the values line up. */}
        <dl className={FIELDS}>
          <Field label={t('alert.field.rule')}>{alert.ruleId}</Field>
          <Field label={t('alert.field.asset')}>{alert.assetName}</Field>
          <Field label={t('alert.field.zone')}>{alert.zone}</Field>
          <Field label={t('alert.field.system')}>{t(`system.${alert.systemType}`)}</Field>
          <Field label={t('alert.field.detection')}><DetectionLabel method={alert.detectionMethod} /></Field>
          <Field label={t('alert.field.incident')}>{alert.incidentId ?? t('alert.field.none')}</Field>
        </dl>
        <dl className={`${FIELDS} mt-3`}>
          <Field label={t('alert.field.firstSeen')}><RelativeTime iso={alert.firstTs} /></Field>
          <Field label={t('alert.field.lastSeen')}><RelativeTime iso={alert.lastTs} /></Field>
          <Field label={t('alert.field.detected')}><RelativeTime iso={alert.detectedTs} /></Field>
        </dl>
      </div>
      <hr className="border-border" />
      <EvidencePanel
        evidence={alert.evidence}
        explanation={alert.explanation}
        explanationSource={alert.explanationSource}
      />
    </div>
  )
}

/** Detail drawer. Open state is owned by the URL (?alert=ID); the caller passes id and onClose. */
/** `onCloseFocus` returns true when it moved focus itself (e.g. back to the opening row). */
export function AlertDrawer({ id, onClose, onCloseFocus }: {
  id: number | undefined
  onClose: () => void
  onCloseFocus?: () => boolean
}) {
  const q = useAlert(id)
  const a = q.data
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => !o && onClose()}>
      <SheetContent
        className="w-full overflow-y-auto sm:max-w-xl"
        onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}
      >
        <SheetHeader>
          <SheetTitle className="text-xl">{a ? a.title : t('alert.detail.title')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-2">
              {a ? (
                <>
                  <SeverityBadge severity={a.severity} />
                  <StatusPill status={a.status} />
                </>
              ) : (
                <Skeleton className="h-5 w-40" aria-hidden />
              )}
            </div>
          </SheetDescription>
        </SheetHeader>
        {q.isPending && q.fetchStatus !== 'idle' && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {q.isError && (
          <div className="px-4">
            {isForbidden(q.error) ? (
              <ForbiddenState message={q.error.message} />
            ) : (
              <ErrorState error={q.error} onRetry={() => void q.refetch()} />
            )}
          </div>
        )}
        {a && <Body alert={a} />}
      </SheetContent>
    </Sheet>
  )
}
