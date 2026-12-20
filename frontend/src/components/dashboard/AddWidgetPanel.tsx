import { Plus } from 'lucide-react'
import { ErrorState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { t, tf } from '@/lib/i18n'

export interface Addable { id: string; title: string; /** Already on the dashboard (it can be added again). */ placed?: boolean }

/** Catalogue entries that can be added. Most types can be added more than once; new widgets land in the first free slot. */
export function AddWidgetPanel({ pending, error, items, full, blocked, onAdd, onRetry }: {
  pending: boolean
  error: Error | null
  items: Addable[]
  /** The 50-widget limit is reached. */
  full: boolean
  /** Why the last add failed. */
  blocked?: string
  onAdd: (id: string) => void
  onRetry: () => void
}) {
  return (
    <section data-widget="__add" aria-labelledby="add-widgets-h" className="rounded-lg border border-border bg-surface p-3">
      <h2 id="add-widgets-h" tabIndex={-1} data-action="heading" className="text-sm font-semibold">{t('builder.add.title')}</h2>
      {blocked && <p role="alert" className="mt-2 text-xs text-critical">{blocked}</p>}
      <div className="mt-2">
        {pending ? <Skeleton className="h-8 w-64" />
          : error ? <ErrorState bare error={error} onRetry={onRetry} />
          : items.length === 0 ? <p className="text-sm text-muted">{t('builder.add.none')}</p>
          : (
            <>
              <ul className="flex flex-wrap gap-2">
                {items.map((w) => (
                  <li key={w.id}>
                    <Button type="button" variant="outline" size="sm" disabled={full} onClick={() => onAdd(w.id)} aria-label={tf(w.placed ? 'builder.add.again' : 'builder.add.label', { title: w.title })}>
                      <Plus aria-hidden />
                      {w.placed ? tf('builder.add.again', { title: w.title }) : w.title}
                    </Button>
                  </li>
                ))}
              </ul>
              {full && <p className="mt-2 text-xs text-muted">{t('builder.add.full')}</p>}
            </>
          )}
      </div>
    </section>
  )
}
