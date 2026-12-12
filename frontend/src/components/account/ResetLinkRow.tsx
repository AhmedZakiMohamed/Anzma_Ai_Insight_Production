import { useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { useForgotPassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'
import { useCountdown } from '@/lib/useCountdown'

const DEFAULT_COOLDOWN = 60

/** "Forgot your current password?" Uses the existing forgot-password endpoint with the user's own email. */
export function ResetLinkRow({ email }: { email: string }) {
  const forgot = useForgotPassword()
  const [sent, setSent] = useState(false)
  const [until, setUntil] = useState(0)
  const wait = useCountdown(until)

  const send = () => {
    if (wait > 0 || forgot.isPending) return
    forgot.mutate({ email }, {
      // Same generic outcome as the public page, whatever the account.
      onSuccess: () => { setSent(true); setUntil(Date.now() + DEFAULT_COOLDOWN * 1000) },
      onError: (err) => { if (isApiError(err) && err.status === 429) setUntil(Date.now() + (err.retryAfter ?? DEFAULT_COOLDOWN) * 1000) },
    })
  }

  const err = forgot.error
  const errorText = !forgot.isError ? '' : !isApiError(err) ? t('account.reset.error.generic')
    : err.status === 0 ? t('account.error.network')
    : err.code === 'AUTH_RATE_LIMITED' ? (wait > 0 ? tf('account.error.rateLimited', { n: wait }) : t('account.error.rateLimited.unknown'))
    : err.status === 503 ? t('forgot.error.unavailable')
    : t('account.reset.error.generic')

  return (
    <div className="max-w-sm space-y-2 text-sm">
      <p className="flex flex-wrap items-center gap-x-1">
        <span className="text-muted">{t('account.reset.prompt')}</span>
        <Button type="button" variant="link" size="sm" className="h-auto p-0" disabled={wait > 0 || forgot.isPending} onClick={send}>
          {forgot.isPending ? t('account.reset.sending') : wait > 0 ? tf('forgot.resend.wait', { n: wait }) : sent ? t('forgot.resend') : t('account.reset.send')}
        </Button>
      </p>
      {sent && !forgot.isError && <p role="status">{t('forgot.sent')}</p>}
      {errorText && (
        <p role="alert" className="flex items-start gap-2 text-critical">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{errorText}</span>
        </p>
      )}
    </div>
  )
}
