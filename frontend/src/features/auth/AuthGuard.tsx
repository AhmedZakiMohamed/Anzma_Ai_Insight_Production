import { Navigate, Outlet, useLocation } from 'react-router'
import { useMe } from '@/api/hooks/useMe'
import { ErrorState, LoadingSkeleton } from '@/components/states'

export function AuthGuard() {
  const { data, error, isPending, refetch } = useMe()
  const { pathname, search } = useLocation()

  if (isPending) return <div className="p-6"><LoadingSkeleton /></div>
  if (error) return <div className="p-6"><ErrorState error={error} onRetry={() => refetch()} /></div>
  if (!data) {
    return <Navigate to={`/login?next=${encodeURIComponent(pathname + search)}`} replace />
  }
  return <Outlet />
}
