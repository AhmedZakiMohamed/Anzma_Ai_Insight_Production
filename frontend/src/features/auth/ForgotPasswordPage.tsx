import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { TriangleAlert } from 'lucide-react'
import { useForgotPassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'
import { useCountdown } from '@/lib/useCountdown'

const DEFAULT_COOLDOWN = 60

function errorText(error: unknown, wait: number) {
  if (!isApiError(error)) return t('forgot.error.generic')
  if (error.status === 0) return t('account.error.network')
  if (error.code === 'AUTH_RATE_LIMITED')
    return wait > 0 ? tf('account.error.rateLimited', { n: wait }) : t('account.error.rateLimited.unknown')
  if (error.status === 503) return t('forgot.error.unavailable')
  return t('forgot.error.generic')
}

export function ForgotPasswordPage() {
  const forgot = useForgotPassword()
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [until, setUntil] = useState(0)
  const wait = useCountdown(until)

  const send = (e?: FormEvent) => {
    e?.preventDefault()
    if (wait > 0 || forgot.isPending) return
    forgot.mutate({ email: email.trim() }, {
      // Always the same outcome for a 202, whatever the account: the page never says whether it exists.
      onSuccess: () => { setSent(true); setUntil(Date.now() + DEFAULT_COOLDOWN * 1000) },
      onError: (err) => { if (isApiError(err) && err.status === 429) setUntil(Date.now() + (err.retryAfter ?? DEFAULT_COOLDOWN) * 1000) },
    })
  }

  return (
    <AuthLayout title={t('forgot.title')} subtitle={sent ? undefined : t('forgot.subtitle')}>
      {forgot.isError && (
        <div role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{errorText(forgot.error, wait)}</span>
        </div>
      )}
      {sent ? (
        <div className="space-y-4">
          <p role="status">{t('forgot.sent')}</p>
          <Button variant="outline" className="w-full" disabled={wait > 0 || forgot.isPending} onClick={() => send()}>
            {wait > 0 ? tf('forgot.resend.wait', { n: wait }) : t('forgot.resend')}
          </Button>
        </div>
      ) : (
        <form onSubmit={send} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="email">{t('login.email')}</Label>
            <Input id="email" type="email" autoComplete="username" required autoFocus dir="ltr" value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button type="submit" className="w-full" disabled={forgot.isPending || wait > 0}>
            {forgot.isPending ? t('forgot.submitting') : wait > 0 ? tf('forgot.resend.wait', { n: wait }) : t('forgot.submit')}
          </Button>
        </form>
      )}
      <Link to="/login" className="inline-block rounded-sm text-sm text-primary underline-offset-4 hover:underline focus-visible:outline-offset-2">
        {t('forgot.back')}
      </Link>
    </AuthLayout>
  )
}
