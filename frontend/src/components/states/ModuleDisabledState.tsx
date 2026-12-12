import { PlugZap } from 'lucide-react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import { StateMessage } from './StateMessage'

/** Shown when a route's module is switched off for this installation (not Forbidden, not 404). */
export function ModuleDisabledState() {
  return (
    <StateMessage
      icon={PlugZap}
      role="status"
      title={t('state.moduleDisabled.title')}
      body={t('state.moduleDisabled.body')}
      action={<Button asChild variant="outline"><Link to="/">{t('state.moduleDisabled.back')}</Link></Button>}
    />
  )
}
