import { ShieldAlert } from 'lucide-react'
import { t } from '@/lib/i18n'
import { StateMessage } from './StateMessage'

export function ForbiddenState({ message }: { message?: string }) {
  return (
    <StateMessage
      icon={ShieldAlert}
      role="alert"
      title={t('state.forbidden.title')}
      body={message ?? t('state.forbidden.body')}
    />
  )
}
