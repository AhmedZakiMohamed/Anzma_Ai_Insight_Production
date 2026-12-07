import { ShieldAlert } from 'lucide-react'
import { t } from '@/lib/i18n'
import { StateMessage } from './StateMessage'

export function ForbiddenState({ message, bare }: { message?: string; bare?: boolean }) {
  return (
    <StateMessage
      icon={ShieldAlert}
      role="alert"
      bare={bare}
      title={t('state.forbidden.title')}
      body={message ?? t('state.forbidden.body')}
    />
  )
}
