import type { ReactNode } from 'react'
import { ErrorState, EmptyState } from '@/components/states'
import { Skeleton } from '@/components/ui/skeleton'
import { AsOfStamp } from '@/components/ui/AsOfStamp'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

export interface PanelStateProps {
  loading?: boolean
  error?: unknown
  onRetry?: () => void
}

interface Props extends PanelStateProps {
  title: string
  asOf?: string
  /** Shown instead of children when there is nothing to draw. */
  empty?: { title: string; body?: string; icon?: Parameters<typeof EmptyState>[0]['icon'] }
  /** No border, background or padding: a titled section whose children draw their own surfaces. */
  bare?: boolean
  /** Body without padding, for content that fills the panel edge to edge. */
  flush?: boolean
  skeletonHeight?: string
  className?: string
  children: ReactNode
}

/** Titled section with an "as of" stamp that handles loading, error and empty states. */
export function Panel({ title, asOf, empty, bare, flush, loading, error, onRetry, skeletonHeight = 'h-40', className, children }: Props) {
  const body = loading ? (
    <div role="status" aria-busy="true" aria-label={t('overview.loading')}>
      <Skeleton className={cn('w-full', skeletonHeight)} />
    </div>
  ) : error ? (
    <ErrorState bare error={error} onRetry={onRetry} />
  ) : empty ? (
    <EmptyState bare title={empty.title} body={empty.body} icon={empty.icon} />
  ) : (
    children
  )
  return (
    <section
      aria-label={title}
      className={cn('min-w-0', !bare && 'overflow-hidden rounded-lg border border-border bg-surface', className)}
    >
      <header className={cn('flex items-center justify-between gap-3', bare ? 'pb-2' : 'px-4 pt-3 pb-2')}>
        <h2 className="text-base font-semibold">{title}</h2>
        {asOf && <AsOfStamp iso={asOf} />}
      </header>
      <div className={cn(!bare && !flush && 'px-4 pb-4')}>{body}</div>
    </section>
  )
}
