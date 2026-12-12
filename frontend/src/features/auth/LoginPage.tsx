import { useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'
import { TriangleAlert } from 'lucide-react'
import { useLogin } from '@/api/hooks/useLogin'
import { useMe } from '@/api/hooks/useMe'
import { isApiError } from '@/api/errors'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tDynamic } from '@/lib/i18n'

/** Only same-origin paths are allowed as redirect targets. */
function safeNext(raw: string | null) {
  return raw && raw.startsWith('/') && !raw.startsWith('//') && !raw.startsWith('/login') ? raw : '/'
}

function loginErrorMessage(error: unknown) {
  if (!isApiError(error)) return t('login.error.generic')
  if (error.status === 0) return t('login.error.network')
  const known = tDynamic(`login.error.${error.code}`, 'login.error.generic')
  return known !== t('login.error.generic') ? known : error.message || known
}

const NOTICES = { reset: 'login.notice.reset', accepted: 'login.notice.accepted' } as const

export function LoginPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const next = safeNext(params.get('next'))
  const noticeKey = NOTICES[params.get('notice') as keyof typeof NOTICES]
  const me = useMe()
  const login = useLogin()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')

  if (me.data) return <Navigate to={next} replace />

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate({ email: email.trim(), password }, { onSuccess: () => navigate(next, { replace: true }) })
  }

  return (
    <AuthLayout title={t('login.title')} subtitle={t('login.subtitle')}>
      <form onSubmit={onSubmit} className="space-y-4">
        {noticeKey && <p role="status" className="rounded-sm bg-surface-2 p-3">{t(noticeKey)}</p>}
        {login.isError && (
          <div role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{loginErrorMessage(login.error)}</span>
          </div>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="email">{t('login.email')}</Label>
          <Input id="email" type="email" autoComplete="username" required dir="ltr" value={email}
            onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <Label htmlFor="password">{t('login.password')}</Label>
            <Link to="/forgot-password" className="rounded-sm text-sm text-primary underline-offset-4 hover:underline focus-visible:outline-offset-2">
              {t('login.forgot')}
            </Link>
          </div>
          <Input id="password" type="password" autoComplete="current-password" required dir="ltr" value={password}
            onChange={(e) => setPassword(e.target.value)} />
        </div>
        <Button type="submit" className="w-full" disabled={login.isPending}>
          {login.isPending ? t('login.submitting') : t('login.submit')}
        </Button>
      </form>
    </AuthLayout>
  )
}
