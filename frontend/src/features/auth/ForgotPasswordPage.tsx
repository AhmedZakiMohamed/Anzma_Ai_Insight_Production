import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { TriangleAlert } from 'lucide-react'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { useResetLinkRequest } from '@/components/auth/useResetLinkRequest'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'

export function ForgotPasswordPage() {
  const { send, pending, status, wait } = useResetLinkRequest()
  const [email, setEmail] = useState('')

  const onSubmit = (e: FormEvent) => { e.preventDefault(); send(email) }
  const problem = status === 'network' ? t('account.error.network')
    : status === 'limited' ? (wait > 0 ? tf('account.error.rateLimited', { n: wait }) : t('account.error.rateLimited.unknown'))
    : ''
  const waitLabel = wait > 0 ? tf('forgot.resend.wait', { n: wait }) : ''

  return (
    <AuthLayout title={t('forgot.title')} subtitle={status === 'sent' ? undefined : t('forgot.subtitle')}>
      {problem && (
        <div role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{problem}</span>
        </div>
      )}
      {status === 'sent' ? (
        <div className="space-y-4">
          {/* The one neutral message: identical for every answer, so it cannot reveal whether the email has an account. */}
          <p role="status">{t('forgot.sent')}</p>
          <Button variant="outline" className="w-full" disabled={pending || wait > 0} onClick={() => send(email)}>
            {pending ? t('forgot.submitting') : waitLabel || t('forgot.resend')}
          </Button>
        </div>
      ) : (
        <form onSubmit={onSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="email">{t('login.email')}</Label>
            <Input id="email" type="email" autoComplete="username" required autoFocus dir="ltr" value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button type="submit" className="w-full" disabled={pending || wait > 0}>
            {pending ? t('forgot.submitting') : waitLabel || t('forgot.submit')}
          </Button>
        </form>
      )}
      <Link to="/login" className="inline-block rounded-sm text-sm text-primary underline-offset-4 hover:underline focus-visible:outline-offset-2">
        {t('forgot.back')}
      </Link>
    </AuthLayout>
  )
}
