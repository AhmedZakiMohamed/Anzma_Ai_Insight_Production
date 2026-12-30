import { Navigate, useLocation } from 'react-router'
import { usePermissions } from '@/api/hooks/usePermissions'
import { useSetupStatus } from '@/api/hooks/useTeams'
import { setupSkipped } from './setupSkip'

/** Opens the Setup page from the start page while no team exists, for someone who can create one. */
export function FirstRunSetup() {
  const { pathname } = useLocation()
  const { can, isPending } = usePermissions()
  const wanted = pathname === '/' && !isPending && can('teams.manage') && !setupSkipped()
  const q = useSetupStatus(wanted)
  return wanted && q.data && !q.data.has_team ? <Navigate to="/admin/setup" replace /> : null
}
