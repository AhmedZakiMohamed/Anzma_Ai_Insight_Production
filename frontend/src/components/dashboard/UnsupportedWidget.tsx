import { PackageX } from 'lucide-react'
import { EmptyState } from '@/components/states'
import { t } from '@/lib/i18n'
import { WidgetFrame } from './WidgetFrame'

/** A widget_id this app does not know. It stays in the layout and is sent back on save. */
export function UnsupportedWidget({ id }: { id: string }) {
  return (
    <WidgetFrame title={t('builder.unsupported.title')}>
      <EmptyState bare icon={PackageX} title={t('builder.unsupported.title')} body={t('builder.unsupported.body')} />
      <p className="mt-2 text-center text-xs text-muted" dir="ltr">{id}</p>
    </WidgetFrame>
  )
}
