// Mock equipment health (dev only, module `equipment`). Fixture: dashboard_equipment-health.json, a copy of the real sample.
// URL switch (remembered for the session, `?mock=` clears it): ?mock=error | slow | empty | forbidden | many | nulls
// `nulls` nulls the optional fields and adds one unknown status, to test N/A and the neutral pill.
// `many` only duplicates the real rows (new asset_id, name suffix) to test 100+ rows.
// System and building filters are applied so the global filter bar can be exercised; hours does not change the fixture.
import { ApiError } from '@/api/errors'
import { mockVariant } from './mode'
import type { EquipmentHealth } from '@/api/models/dashboard_equipment-health'
import type { DashboardFilters } from '@/api/normalize'
import filtersJson from './dashboard_filters.json'
import sampleJson from './dashboard_equipment-health.json'

const COPIES = 10
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

export async function mockEquipmentHealth(f: DashboardFilters): Promise<EquipmentHealth> {
  const mode = mockVariant()
  await delay(mode === 'slow' ? 3000 : 300)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the equipment health request failed.')
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Missing permission: equipment.view.')

  const raw = sampleJson as unknown as EquipmentHealth
  if (mode === 'empty') return { ...raw, items: [] }

  const buildings = (filtersJson as { buildings: { building_code: string; name: string }[] }).buildings
  const buildingName = f.building ? buildings.find((b) => b.building_code === f.building)?.name : undefined
  let items = raw.items
  if (mode === 'many') {
    items = Array.from({ length: COPIES }, (_, k) =>
      raw.items.map((i) => (k === 0 ? i : { ...i, asset_id: i.asset_id + k * 1000, name: `${i.name} (copy ${k})` })),
    ).flat()
  }
  items = items.filter(
    (i) => (!f.systemType || i.system_type === f.systemType) && (!f.building || i.building === buildingName),
  )
  if (mode === 'nulls') {
    const wire = (x: unknown) => x as EquipmentHealth['items'][number]
    items = items.map((i, k) =>
      k % 3 === 0
        ? wire({ ...i, reason: null, last_seen: null, floor: null, events: null, faults: null, warnings: null, criticals: null, active_criticals: null })
        : k % 3 === 1
          ? wire({ ...i, status: 'NO_DATA' })
          : i,
    )
  }
  return { ...raw, items }
}
