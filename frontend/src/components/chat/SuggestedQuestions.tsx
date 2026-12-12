import { EmptyState, ErrorState, ForbiddenState } from '@/components/states'
import { Skeleton } from '@/components/ui/skeleton'
import { isForbidden } from '@/api/errors'
import { t, tf } from '@/lib/i18n'
import { cn } from '@/lib/utils'

interface Props {
  questions: string[]
  extra: string[]
  loading: boolean
  error: Error | null
  onRetry: () => void
  /** Puts the text into the composer; the operator still sends it. */
  onPick: (text: string) => void
  disabled?: boolean
  /** Stacked list for the empty conversation; chips otherwise. */
  stacked?: boolean
}

/** Questions from GET /chat/questions (`questions` then `extra`). Intents carry no documented meaning and are not shown. */
export function SuggestedQuestions({ questions, extra, loading, error, onRetry, onPick, disabled, stacked }: Props) {
  if (loading) return <div role="status" aria-label={t('state.loading')} className="space-y-1.5"><Skeleton className="h-8 w-2/3" /><Skeleton className="h-8 w-1/2" /></div>
  if (error) return isForbidden(error) ? <ForbiddenState bare message={error.message} /> : (
    <div className="space-y-2">
      <p className="text-sm text-muted">{t('chat.suggest.error')}</p>
      <ErrorState bare error={error} onRetry={onRetry} />
    </div>
  )
  const all = [...questions, ...extra]
  if (all.length === 0) return <EmptyState bare title={t('chat.suggest.none.title')} body={t('chat.suggest.none.body')} />
  return (
    <ul className={cn(stacked ? 'flex flex-col items-start gap-1.5' : 'flex flex-wrap gap-1.5')}>
      {all.map((q, i) => (
        <li key={`${i}-${q}`}>
          <button
            type="button"
            disabled={disabled}
            aria-label={tf('chat.suggest.pick', { q })}
            onClick={() => onPick(q)}
            className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-start text-sm hover:bg-surface-2 focus-visible:outline-offset-2 disabled:opacity-50"
          >
            {q}
          </button>
        </li>
      ))}
    </ul>
  )
}
