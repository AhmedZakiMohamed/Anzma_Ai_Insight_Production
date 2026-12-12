import { useContext, type ReactNode } from 'react'
import { ErrorState, EmptyState } from '@/components/states'
import { Skeleton } from '@/components/ui/skeleton'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { EmbeddedPanelContext } from './panelContext'

export interface PanelStateProps {
  loading?: boolean
  error?: unknown
  onRetry?: () => void
}

interface Props extends PanelStateProps {
  title: string
  /** Shown instead of children when there is nothing to draw. */
  empty?: { title: string; body?: string; icon?: Parameters<typeof EmptyState>[0]['icon']; action?: ReactNode }
  /** No border, background or padding: a titled section whose children draw their own surfaces. */
  bare?: boolean
  /** Keep the title for assistive tech only (its parent already shows the same name). */
  titleHidden?: boolean
  /** Body without padding, for content that fills the panel edge to edge. */
  flush?: boolean
  /** Loading placeholder shaped like the content; defaults to a blank block. */
  skeleton?: ReactNode
  className?: string
  children: ReactNode
}

/** Titled section that handles loading, error and empty states. */
export function Panel({ title, empty, bare, flush, titleHidden, loading, error, onRetry, skeleton, className, children }: Props) {
  const body = loading ? (
    <div role="status" aria-busy="true" aria-label={t('overview.loading')}>
      {skeleton ?? <Skeleton className="h-40 w-full" />}
    </div>
  ) : error ? (
    <ErrorState bare error={error} onRetry={onRetry} />
  ) : empty ? (
    <EmptyState bare title={empty.title} body={empty.body} icon={empty.icon} action={empty.action} />
  ) : (
    children
  )
  const embedded = useContext(EmbeddedPanelContext)
  const card = !bare && !embedded
  const Heading = embedded ? 'h3' : 'h2'
  return (
    <section
      aria-label={title}
      className={cn('min-w-0', card && 'overflow-hidden rounded-lg border border-border bg-surface', className)}
    >
      <header className={titleHidden ? 'sr-only' : card ? 'px-4 pt-3 pb-2' : 'pb-2'}>
        <Heading className="text-base font-semibold">{title}</Heading>
      </header>
      <div className={cn(card && !flush && 'px-4 pb-4')}>{body}</div>
    </section>
  )
}
