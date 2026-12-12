import { Link, useNavigate } from 'react-router'
import { useAcceptInvite, useResetPassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { SetPasswordForm, type Purpose } from '@/components/auth/SetPasswordForm'
import { StateMessage } from '@/components/states/StateMessage'
import { Button } from '@/components/ui/button'
import { TriangleAlert } from 'lucide-react'
import { t } from '@/lib/i18n'
import { useFragmentToken } from './useFragmentToken'

const NOTICE = { reset: 'reset', accept: 'accepted' } as const

/** /reset-password and /accept-invite: same form, different copy and endpoint. */
export function SetPasswordPage({ purpose }: { purpose: Purpose }) {
  const token = useFragmentToken()
  const navigate = useNavigate()
  const reset = useResetPassword()
  const accept = useAcceptInvite()
  const m = purpose === 'reset' ? reset : accept
  // The link target when the token is unusable: reset can request a new link itself, an invite needs an administrator.
  const fallback = purpose === 'reset'
    ? { to: '/forgot-password', label: t('account.link.requestNew') }
    : { to: '/login', label: t('account.link.toLogin') }

  const unusable = (title: string, body: string) => (
    <AuthLayout title={t(`account.${purpose}.title`)}>
      <StateMessage bare icon={TriangleAlert} role="alert" title={title} body={body}
        action={<Button asChild variant="outline" size="sm"><Link to={fallback.to}>{fallback.label}</Link></Button>} />
    </AuthLayout>
  )

  if (!token) return unusable(t('account.link.incomplete.title'), t(`account.link.incomplete.${purpose}`))
  if (isApiError(m.error) && m.error.code === 'ACCOUNT_TOKEN_INVALID')
    return unusable(t('account.token.invalid.title'), t(`account.token.invalid.${purpose}`))

  return (
    <AuthLayout title={t(`account.${purpose}.title`)} subtitle={t(`account.${purpose}.subtitle`)}>
      <SetPasswordForm
        purpose={purpose}
        pending={m.isPending}
        submit={(password, { onError }) =>
          m.mutate({ token, password }, {
            onSuccess: () => navigate(`/login?notice=${NOTICE[purpose]}`, { replace: true }),
            onError,
          })
        }
      />
    </AuthLayout>
  )
}
