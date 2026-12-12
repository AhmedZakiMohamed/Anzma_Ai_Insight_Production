import { useMe } from './useMe'
import { SWITCHABLE_MODULES, type ModuleId } from '@/lib/modules'

/** The only reader of `enabledModules`. Extend here with permissions later. */
export function useModules() {
  const { data, isPending } = useMe()
  const enabled = data?.enabledModules ?? null
  const isModuleEnabled = (id?: ModuleId): boolean => {
    if (!id || enabled === null) return true
    if (!SWITCHABLE_MODULES.includes(id)) return true
    return enabled.includes(id)
  }
  return { isModuleEnabled, isPending }
}
