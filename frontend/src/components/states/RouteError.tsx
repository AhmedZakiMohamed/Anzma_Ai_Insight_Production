import { useNavigate, useRouteError } from 'react-router'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import { ErrorState } from './ErrorState'

/** Route-level errorElement: replaces the router's default error page. */
export function RouteError() {
  const error = useRouteError()
  const navigate = useNavigate()
  return (
    <div className="mx-auto max-w-xl space-y-3 p-6">
      <ErrorState error={error} onRetry={() => window.location.reload()} />
      <Button variant="outline" size="sm" onClick={() => void navigate('/alerts', { replace: true })}>
        {t('state.backToAlerts')}
      </Button>
    </div>
  )
}
