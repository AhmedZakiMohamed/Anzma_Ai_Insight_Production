import { useRef, useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'
import { TriangleAlert } from 'lucide-react'
import { useLogin } from '@/api/hooks/useLogin'
import { useMe } from '@/api/hooks/useMe'
import { isApiError } from '@/api/errors'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { PasswordField } from '@/components/auth/PasswordField'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'
import { useCountdown } from '@/lib/useCountdown'

/** Only same-origin paths are allowed as redirect targets. */
function safeNext(raw: string | null) {
  return raw && raw.startsWith('/') && !raw.startsWith('//') && !raw.includes('\\') && !raw.startsWith('/login') ? raw : '/'
}

/** Never says which field was wrong and never shows server text: bad credentials (401/422) share one message. */
function loginErrorMessage(error: unknown, wait: number) {
  if (!isApiError(error)) return t('login.error.generic')
  if (error.status === 0) return t('login.error.network')
  if (error.status === 429) return wait > 0 ? tf('login.error.rateLimited', { n: wait }) : t('login.error.AUTH_RATE_LIMITED')
  if (error.status === 401 || error.status === 422 || error.code === 'AUTH_INVALID_CREDENTIALS') return t('login.error.AUTH_INVALID_CREDENTIALS')
  return t('login.error.generic')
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
  const [until, setUntil] = useState(0)
  const wait = useCountdown(until)
  const passwordRef = useRef<HTMLInputElement>(null)

  if (me.data) return <Navigate to={next} replace />

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (login.isPending || wait > 0) return
    login.mutate({ email: email.trim(), password }, {
      onSuccess: () => { setPassword(''); navigate(next, { replace: true }) },
      onError: (err) => {
        // A failed attempt never keeps the password in memory. A 429 waits exactly the server's Retry-After (none is invented).
        setPassword('')
        if (isApiError(err) && err.status === 429 && err.retryAfter) setUntil(Date.now() + err.retryAfter * 1000)
        passwordRef.current?.focus()
      },
    })
  }

  return (
    <AuthLayout title={t('login.title')} subtitle={t('login.subtitle')}>
      <form onSubmit={onSubmit} className="space-y-4">
        {noticeKey && <p role="status" className="rounded-sm bg-surface-2 p-3">{t(noticeKey)}</p>}
        {login.isError && (
          <div role="alert" className="flex items-start gap-2 rounded-sm bg-critical-bg p-3 text-critical">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{loginErrorMessage(login.error, wait)}</span>
          </div>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="email">{t('login.email')}</Label>
          <Input id="email" type="email" autoComplete="username" required dir="ltr" value={email}
            onChange={(e) => setEmail(e.target.value)} />
        </div>
        <PasswordField
          id="password"
          inputRef={passwordRef}
          autoComplete="current-password"
          label={t('login.password')}
          labelEnd={
            <Link to="/forgot-password" className="rounded-sm text-sm text-primary underline-offset-4 hover:underline focus-visible:outline-offset-2">
              {t('login.forgot')}
            </Link>
          }
          value={password}
          onChange={setPassword}
        />
        <Button type="submit" className="w-full" disabled={login.isPending || wait > 0}>
          {login.isPending ? t('login.submitting') : wait > 0 ? tf('login.wait', { n: wait }) : t('login.submit')}
        </Button>
      </form>
    </AuthLayout>
  )
}
