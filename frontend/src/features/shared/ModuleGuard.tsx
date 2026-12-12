import type { ReactNode } from 'react'
import { useModules } from '@/api/hooks/useModules'
import { LoadingSkeleton, ModuleDisabledState } from '@/components/states'
import type { ModuleId } from '@/lib/modules'

/** Renders the page only when its module is enabled; waits for /auth/me before deciding. */
export function ModuleGuard({ module, children }: { module: ModuleId; children: ReactNode }) {
  const { isModuleEnabled, isPending } = useModules()
  if (isPending) return <div className="p-6"><LoadingSkeleton /></div>
  if (!isModuleEnabled(module)) return <div className="p-6"><ModuleDisabledState /></div>
  return <>{children}</>
}
