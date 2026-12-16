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
  const [token, clearToken] = useFragmentToken()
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

  if (isApiError(m.error) && m.error.code === 'ACCOUNT_TOKEN_INVALID')
    return unusable(t('account.token.invalid.title'), t(`account.token.invalid.${purpose}`))
  if (!token) return unusable(t('account.link.incomplete.title'), t(`account.link.incomplete.${purpose}`))

  return (
    <AuthLayout title={t(`account.${purpose}.title`)} subtitle={t(`account.${purpose}.subtitle`)}>
      <SetPasswordForm
        purpose={purpose}
        pending={m.isPending}
        submit={(password, { onError }) =>
          m.mutate({ token, password }, {
            // The token is dropped as soon as the attempt is final (used, or rejected as invalid). It stays only after
            // an error the user can fix and retry with the same link (password policy, rate limit, network, server).
            onSuccess: () => { clearToken(); navigate(`/login?notice=${NOTICE[purpose]}`, { replace: true }) },
            onError: (err) => {
              if (isApiError(err) && err.code === 'ACCOUNT_TOKEN_INVALID') clearToken()
              onError(err)
            },
          })
        }
      />
    </AuthLayout>
  )
}
