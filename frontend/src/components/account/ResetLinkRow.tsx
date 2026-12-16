import { TriangleAlert } from 'lucide-react'
import { useResetLinkRequest } from '@/components/auth/useResetLinkRequest'
import { Button } from '@/components/ui/button'
import { t, tf } from '@/lib/i18n'

/** "Forgot your current password?" Uses POST /auth/forgot-password with the user's own email; the outcome is always the neutral message. */
export function ResetLinkRow({ email }: { email: string }) {
  const { send, pending, status, wait } = useResetLinkRequest()
  const problem = status === 'network' ? t('account.error.network')
    : status === 'limited' ? (wait > 0 ? tf('account.error.rateLimited', { n: wait }) : t('account.error.rateLimited.unknown'))
    : ''

  return (
    <div className="max-w-sm space-y-2 text-sm">
      <p className="flex flex-wrap items-center gap-x-1">
        <span className="text-muted">{t('account.reset.prompt')}</span>
        <Button type="button" variant="link" size="sm" className="h-auto p-0" disabled={pending || wait > 0} onClick={() => send(email)}>
          {pending ? t('account.reset.sending') : wait > 0 ? tf('forgot.resend.wait', { n: wait }) : status === 'sent' ? t('forgot.resend') : t('account.reset.send')}
        </Button>
      </p>
      {status === 'sent' && <p role="status">{t('forgot.sent')}</p>}
      {problem && (
        <p role="alert" className="flex items-start gap-2 text-critical">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{problem}</span>
        </p>
      )}
    </div>
  )
}
