import { useState } from 'react'
import { useForgotPassword } from '@/api/hooks/useAccount'
import { isApiError } from '@/api/errors'
import { useCountdown } from '@/lib/useCountdown'

type Status = 'idle' | 'sent' | 'limited' | 'network'

/**
 * POST /auth/forgot-password with the shared privacy rule: whatever the server answers (202, 503, 4xx, 5xx) the UI shows the
 * same neutral "sent" outcome, so it never reveals whether an account exists or whether delivery worked. Only two answers differ,
 * and neither depends on the account: a 429 (wait the server's Retry-After; no invented cooldown) and no answer at all (network).
 */
export function useResetLinkRequest() {
  const forgot = useForgotPassword()
  const [status, setStatus] = useState<Status>('idle')
  const [until, setUntil] = useState(0)
  const wait = useCountdown(until)

  const send = (email: string) => {
    if (forgot.isPending || wait > 0) return
    forgot.mutate({ email: email.trim() }, {
      onSuccess: () => setStatus('sent'),
      onError: (err) => {
        if (isApiError(err) && err.status === 0) return setStatus('network')
        if (isApiError(err) && err.status === 429) {
          setStatus('limited')
          setUntil(err.retryAfter ? Date.now() + err.retryAfter * 1000 : 0)
          return
        }
        setStatus('sent')
      },
    })
  }

  // A 429 with a known Retry-After stops being shown once it has elapsed.
  const shown: Status = status === 'limited' && until > 0 && wait === 0 ? 'idle' : status
  return { send, pending: forgot.isPending, status: shown, wait }
}
