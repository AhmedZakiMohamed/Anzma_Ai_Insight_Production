import type { ReactNode } from 'react'
import { isForbidden } from '@/api/errors'
import { EmptyState, ErrorState, ForbiddenState, TableSkeleton } from '@/components/states'

export interface EmptyCopy { title: string; body: string; action?: ReactNode }

/**
 * The bordered panel every admin list lives in: loading, error / forbidden, the three empty cases, or the table.
 * `empty` is picked by the page: truly empty, filtered, or past the last page (each with its own copy and next action).
 */
export function AdminPanel({ pending, error, hasData, empty, columns, onRetry, notice, children }: {
  pending: boolean
  error: unknown
  hasData: boolean
  empty?: EmptyCopy
  columns: number
  onRetry: () => void
  /** Replaces everything else (e.g. an invalid filter combination that blocks the request). */
  notice?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="overflow-clip rounded-lg border border-border bg-surface max-lg:overflow-x-auto">
      {notice ? (
        <div className="p-6">{notice}</div>
      ) : (
        <>
          {pending && <TableSkeleton columns={columns} />}
          {!!error && !hasData && (
            <div className="p-6">
              {isForbidden(error) ? <ForbiddenState bare message={(error as Error).message} /> : <ErrorState bare error={error} onRetry={onRetry} />}
            </div>
          )}
          {hasData && empty && (
            <div className="p-6"><EmptyState bare title={empty.title} body={empty.body} action={empty.action} /></div>
          )}
          {hasData && !empty && (
            <>
              {!!error && <div className="border-b border-border p-3"><ErrorState bare error={error} onRetry={onRetry} /></div>}
              {children}
            </>
          )}
        </>
      )}
    </div>
  )
}
