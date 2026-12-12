import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { USE_MOCKS } from '@/mocks'
import { mockEquipmentHealth } from '@/mocks/equipmentHealth'
import type { EquipmentHealth } from '../models/dashboard_equipment-health'
import { request } from '../client'
import { keys } from '../keys'
import { dashboardFiltersToQuery, normalizeEquipmentHealth, type DashboardFilters } from '../normalize'

/** GET /dashboard/equipment-health. No server paging: the screen filters, sorts and pages on the client. */
export function useEquipmentHealth(filters: DashboardFilters) {
  return useQuery({
    queryKey: keys.equipment.health(filters),
    queryFn: async () =>
      normalizeEquipmentHealth(
        USE_MOCKS
          ? await mockEquipmentHealth(filters)
          : await request<EquipmentHealth>('/dashboard/equipment-health', { query: dashboardFiltersToQuery(filters) }),
      ),
    placeholderData: keepPreviousData,
  })
}
