import { useEffect, useRef, useState } from 'react'
import { Loader2, Sparkles, X } from 'lucide-react'
import { explainFailureMessage } from '@/api/alertWriteErrors'
import { isAbort } from '@/api/chatErrors'
import { useExplainAlert } from '@/api/hooks/useAlertWrites'
import { usePermissions } from '@/api/hooks/usePermissions'
import type { RawExplainResult } from '@/api/models/alert_writes'
import { DisabledReason } from '@/components/admin/DisabledReason'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

const PERMISSION = 'alerts.explain'

/**
 * "Explain this alert" (POST /alerts/{id}/explain). One button: while the request runs the same button becomes Cancel,
 * so keyboard focus never moves. The result is handed to the parent (it renders the explanation as plain text); this
 * component owns the progress, the cancelled note, the deterministic-fallback note and the "unavailable" state.
 * The parent re-keys it per alert, so a result or error never carries over to another alert.
 */
export function ExplainControl({ alertId, hasResult, onResult }: {
  alertId: number
  hasResult: boolean
  onResult: (r: RawExplainResult) => void
}) {
  const { can, denyReason } = usePermissions()
  const m = useExplainAlert()
  const ctrl = useRef<AbortController | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const [source, setSource] = useState<string | null>(null)
  // Leaving the alert (unmount) stops the request; the server may still finish it.
  useEffect(() => () => ctrl.current?.abort(), [])

  const denied = can(PERMISSION) ? undefined : denyReason(PERMISSION)
  const failed = m.isError && !isAbort(m.error)

  const start = () => {
    ctrl.current = new AbortController()
    setCancelled(false)
    setSource(null)
    m.mutate(
      { id: alertId, signal: ctrl.current.signal },
      {
        onSuccess: (r) => { setSource(r.ai_source); onResult(r) },
        onError: (e) => { if (isAbort(e)) setCancelled(true) },
      },
    )
  }
  const cancel = () => ctrl.current?.abort()

  return (
    <div className="space-y-2">
      <DisabledReason reason={denied}>
        <Button
          variant="outline"
          size="sm"
          disabled={!!denied}
          aria-busy={m.isPending}
          onClick={m.isPending ? cancel : start}
        >
          {m.isPending ? <X aria-hidden /> : <Sparkles aria-hidden />}
          {m.isPending ? t('alerts.explain.cancel') : hasResult || failed ? t('alerts.explain.again') : t('alerts.explain.button')}
        </Button>
      </DisabledReason>
      <div role="status" aria-live="polite" className="space-y-1 text-sm">
        {m.isPending && (
          <p className="flex items-center gap-2 text-muted">
            <Loader2 className="size-4 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />
            {t('alerts.explain.running')}
          </p>
        )}
        {cancelled && !m.isPending && <p className="text-muted">{t('alerts.explain.cancelled')}</p>}
        {m.isSuccess && source === 'fallback' && <p className="text-muted">{t('alerts.explain.fallback')}</p>}
        {m.isSuccess && source === 'rules' && <p className="text-muted">{t('alerts.explain.rules')}</p>}
        {failed && (
          <div className="rounded-lg border border-border p-3" role="alert">
            <p className="font-medium">{t('alerts.explain.unavailable.title')}</p>
            <p className="text-muted">{explainFailureMessage(m.error)}</p>
          </div>
        )}
      </div>
    </div>
  )
}
