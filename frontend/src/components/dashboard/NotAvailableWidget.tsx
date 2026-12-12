import { Construction } from 'lucide-react'
import { EmptyState } from '@/components/states'
import { t } from '@/lib/i18n'

/** For widgets whose data shape is not confirmed yet. Shows no invented data. */
export function NotAvailableWidget() {
  return <EmptyState bare icon={Construction} title={t('builder.notAvailable.title')} body={t('builder.notAvailable.body')} />
}
