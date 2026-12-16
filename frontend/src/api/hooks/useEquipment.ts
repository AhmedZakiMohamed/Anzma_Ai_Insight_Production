import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { mockEquipmentHealth } from '@/mocks/equipmentHealth'
import { isMock } from '@/mocks/mode'
import type { EquipmentHealth } from '../models/dashboard_equipment-health'
import { request } from '../client'
import { keys } from '../keys'
import { dashboardFiltersToQuery, normalizeEquipmentHealth, type DashboardFilters } from '../normalize'

/**
 * GET /dashboard/equipment-health (server filters: hours, system_type, building). No server paging: the screen filters, sorts and pages on the client.
 * The Equipment page and the equipment_health widget call this hook, so equal filters share one query and one request.
 */
export function useEquipmentHealth(filters: DashboardFilters) {
  const mock = isMock('equipment')
  // Only the three server filters key the query, whatever else a caller's object carries.
  const f: DashboardFilters = { hours: filters.hours, systemType: filters.systemType, building: filters.building }
  return useQuery({
    queryKey: keys.equipment.health(f, mock),
    queryFn: async () =>
      normalizeEquipmentHealth(
        mock
          ? await mockEquipmentHealth(f)
          : await request<EquipmentHealth>('/dashboard/equipment-health', { query: dashboardFiltersToQuery(f) }),
      ),
    placeholderData: keepPreviousData,
  })
}
