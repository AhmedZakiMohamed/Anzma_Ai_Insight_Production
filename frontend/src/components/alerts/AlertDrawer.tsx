import { useState, type ReactNode } from 'react'
import { useAlert } from '@/api/hooks/useAlert'
import { isForbidden } from '@/api/errors'
import { systemLabel, type AlertDetail } from '@/api/normalize'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { DetectionLabel } from '@/components/ui/DetectionLabel'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { SeverityBadge } from '@/components/ui/SeverityBadge'
import { Skeleton } from '@/components/ui/skeleton'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { StatusPill } from '@/components/ui/StatusPill'
import { t } from '@/lib/i18n'
import type { RawExplainResult } from '@/api/models/alert_writes'
import { EvidencePanel } from './EvidencePanel'
import { ExplainControl } from './ExplainControl'

const na = t('common.na')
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
  // A fresh explanation replaces the stored one on screen; the parent re-keys Body per alert, so it never leaks to another.
  const [fresh, setFresh] = useState<RawExplainResult | null>(null)
  return (
    <div className="space-y-5 px-4 pb-6">
      {alert.summary && <p className="max-w-prose text-sm">{alert.summary}</p>}
      <div>
        {/* Same fixed label column in both groups so the values line up. */}
        <dl className={FIELDS}>
          <Field label={t('alert.field.rule')}>{alert.ruleId || na}</Field>
          <Field label={t('alert.field.asset')}>{alert.assetName || na}</Field>
          <Field label={t('alert.field.zone')}>{alert.zone || na}</Field>
          <Field label={t('alert.field.system')}>{systemLabel(alert.systemType)}</Field>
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
        explanation={fresh ? ({ ...fresh } as Record<string, unknown>) : alert.explanation}
        explanationSource={fresh ? fresh.ai_source : alert.explanationSource}
        explanationAction={<ExplainControl key={alert.id} alertId={alert.id} hasResult={!!fresh || alert.explanation != null} onResult={setFresh} />}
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
              ) : q.isPending ? (
                <Skeleton className="h-5 w-40" aria-hidden />
              ) : null}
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
        {a && <Body key={a.id} alert={a} />}
      </SheetContent>
    </Sheet>
  )
}
