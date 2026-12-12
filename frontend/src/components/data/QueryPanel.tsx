import type { ReactNode } from 'react'
import { isForbidden } from '@/api/errors'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'
import type { MessageKey } from '@/lib/i18n'

interface Props {
  pending: boolean
  error: Error | null
  hasData: boolean
  /** Server total for the current filters. */
  total: number
  /** Rows on the current page. */
  shown: number
  /** Local filters (state, search): empty results read as "no match". */
  filtersActive: boolean
  /** Global system/building filters are set: the "nothing in scope" empty state offers to clear them. */
  scopeActive: boolean
  columns: number
  copy: { empty: [MessageKey, MessageKey]; filtered: [MessageKey, MessageKey]; page: [MessageKey, MessageKey] }
  onRetry: () => void
  onClear: () => void
  onFirstPage: () => void
  /** Table and pagination; rendered only when the page has rows. */
  children: ReactNode
}

/** The shared panel states for a server-paged table: loading, error/forbidden, empty (none, no match, past last page). */
export function QueryPanel({
  pending, error, hasData, total, shown, filtersActive, scopeActive, columns, copy, onRetry, onClear, onFirstPage, children,
}: Props) {
  const box = (node: ReactNode) => <div className="p-6">{node}</div>
  return (
    <div className="overflow-clip rounded-lg border border-border bg-surface max-lg:overflow-x-auto">
      {pending && <TableSkeleton columns={columns} />}
      {error && !hasData && box(isForbidden(error) ? <ForbiddenState bare message={error.message} /> : <ErrorState bare error={error} onRetry={onRetry} />)}
      {hasData && total === 0 && box(
        filtersActive
          ? <EmptyState bare title={t(copy.filtered[0])} body={t(copy.filtered[1])} action={<Button variant="outline" size="sm" onClick={onClear}>{t('filter.clear')}</Button>} />
          : <EmptyState bare title={t(copy.empty[0])} body={t(copy.empty[1])} action={scopeActive ? <Button variant="outline" size="sm" onClick={onClear}>{t('filter.clear')}</Button> : undefined} />,
      )}
      {hasData && total > 0 && shown === 0 && box(
        <EmptyState bare title={t(copy.page[0])} body={t(copy.page[1])} action={<Button variant="outline" size="sm" onClick={onFirstPage}>{t('freshness.empty.page.action')}</Button>} />,
      )}
      {hasData && shown > 0 && (
        <>
          {error && (
            <div className="border-b border-border p-3">
              <ErrorState bare error={error} onRetry={onRetry} />
            </div>
          )}
          {children}
        </>
      )}
    </div>
  )
}
