import { TriangleAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { isApiError } from '@/api/errors'
import { t } from '@/lib/i18n'
import { StateMessage } from './StateMessage'

/** Shows the backend `detail.message` when available. */
export function ErrorState({ error, onRetry, bare }: { error?: unknown; onRetry?: () => void; bare?: boolean }) {
  const message = isApiError(error) && error.message ? error.message : t('state.error.fallback')
  return (
    <StateMessage
      icon={TriangleAlert}
      tone="critical"
      role="alert"
      bare={bare}
      title={t('state.error.title')}
      body={message}
      action={
        onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            {t('state.retry')}
          </Button>
        )
      }
    />
  )
}
