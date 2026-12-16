import { useEffect, useRef } from 'react'
import { Loader2 } from 'lucide-react'
import { useRunDetection } from '@/api/hooks/useAlertWrites'
import { runFailureMessage } from '@/api/alertWriteErrors'
import {
  AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { formatDateTime, formatNumber } from '@/lib/format'
import { t } from '@/lib/i18n'

const STATS = ['detected', 'new_alerts', 'incidents_created', 'alerts_attached'] as const
const safeDate = (iso: string | null | undefined) => {
  if (!iso) return null
  const d = formatDateTime(iso)
  return d && !d.includes('Invalid') ? d : null
}

/**
 * Confirm, run, show the result. One dialog, four states: ask, running (cannot be dismissed), result, error.
 * Focus starts on Cancel (the safe button); on a result or an error it moves to the primary follow-up button.
 */
export function RunDetectionDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const m = useRunDetection()
  const doneRef = useRef<HTMLButtonElement>(null)
  const { reset } = m
  useEffect(() => { if (!open) reset() }, [open, reset])
  useEffect(() => { if (m.isSuccess || m.isError) doneRef.current?.focus() }, [m.isSuccess, m.isError])

  const r = m.data
  const from = safeDate(r?.window?.from)
  const to = safeDate(r?.window?.to)
  return (
    <AlertDialog open={open} onOpenChange={(o) => !m.isPending && onOpenChange(o)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{m.isSuccess ? t('alerts.run.done.title') : t('alerts.run.title')}</AlertDialogTitle>
          <AlertDialogDescription>{m.isSuccess ? (r!.new_alerts === 0 ? t('alerts.run.done.nothing') : t('alerts.run.done.body')) : t('alerts.run.body')}</AlertDialogDescription>
        </AlertDialogHeader>

        {/* One live region for progress, result and error, so each change is announced. */}
        <div role={m.isError ? 'alert' : 'status'} aria-live={m.isError ? 'assertive' : 'polite'} className="space-y-3 text-sm">
          {m.isPending && (
            <p className="flex items-center gap-2">
              <Loader2 className="size-4 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />
              {t('alerts.run.running')}
            </p>
          )}
          {m.isError && <p className="text-destructive">{runFailureMessage(m.error)}</p>}
          {r && (
            <>
              <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1">
                {STATS.map((k) => (
                  <div key={k} className="contents">
                    <dt className="text-muted">{t(`alerts.run.stat.${k}`)}</dt>
                    <dd className="text-end font-medium tabular-nums">{formatNumber(r[k])}</dd>
                  </div>
                ))}
              </dl>
              {from && to && <p className="text-muted">{t('alerts.run.window')}: <bdi>{from}</bdi> – <bdi>{to}</bdi></p>}
              {r.limitations.length > 0 && (
                <div>
                  <h3 className="font-medium">{t('alerts.run.limitations')}</h3>
                  <ul className="list-disc space-y-1 ps-5 text-muted">
                    {r.limitations.map((l, i) => <li key={i} className="break-words">{l}</li>)}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>

        <AlertDialogFooter>
          {m.isSuccess ? (
            <Button ref={doneRef} onClick={() => onOpenChange(false)}>{t('alerts.run.close')}</Button>
          ) : (
            <>
              <Button variant="outline" disabled={m.isPending} onClick={() => onOpenChange(false)}>
                {m.isError ? t('alerts.run.close') : t('alerts.run.cancel')}
              </Button>
              <Button ref={m.isError ? doneRef : undefined} disabled={m.isPending} aria-busy={m.isPending} onClick={() => m.mutate()}>
                {m.isPending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
                {m.isError ? t('alerts.run.retry') : t('alerts.run.confirm')}
              </Button>
            </>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
