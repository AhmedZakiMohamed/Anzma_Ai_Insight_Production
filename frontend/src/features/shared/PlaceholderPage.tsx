import { EmptyState } from '@/components/states'
import { t, type MessageKey } from '@/lib/i18n'

export function PlaceholderPage({ title, empty }: { title: MessageKey; empty: MessageKey }) {
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">{t(title)}</h1>
      <EmptyState title={t(title)} body={t(empty)} />
    </div>
  )
}
