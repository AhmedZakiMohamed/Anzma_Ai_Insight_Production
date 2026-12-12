// Mock analytics (VITE_USE_MOCKS=true). There is NO verified response sample: the result below follows the DRAFT, UNVERIFIED
// shape in docs/draft-shapes.md "Analytics result" and exists only so Export can be built and tested.
// URL switch (reload after changing it): ?mock=error | slow | forbidden | many (12,000 rows, above the export limit)
import { ApiError } from '@/api/errors'
import type { RawAnalyticsRequest, RawDraftAnalyticsResult } from '@/api/models/analytics'

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const AS_OF = '2026-12-08T14:30:00Z'
const MANY = 12_000
const NORMAL = 24

function build(body: RawAnalyticsRequest, count: number): RawDraftAnalyticsResult {
  const doors = body.analysis === 'doors.after_hours'
  const t0 = Date.parse(AS_OF)
  const rows = Array.from({ length: count }, (_, i) => {
    const last = new Date(t0 - ((i * 7919) % 400_000) * 60_000).toISOString()
    return doors
      ? { door: `Door ${String(i + 1).padStart(4, '0')}`, building: body.building_code ?? ['HQ', 'ANNEX', 'DEPOT'][i % 3], events: (i * 37) % 91, after_hours_pct: ((i * 13) % 1000) / 10, last_event: last }
      : { device: `Device ${String(i + 1).padStart(4, '0')}`, system: ['ACCESS', 'NETWORK', 'CCTV'][i % 3], offline_count: (i * 11) % 40, avg_offline_minutes: ((i * 17) % 5000) / 10, last_offline: last }
  })
  return {
    columns: doors
      ? [
          { key: 'door', label: 'Door', type: 'string' },
          { key: 'building', label: 'Building', type: 'string' },
          { key: 'events', label: 'After-hours events', type: 'number' },
          { key: 'after_hours_pct', label: 'Share after hours (%)', type: 'number' },
          { key: 'last_event', label: 'Last event', type: 'datetime' },
        ]
      : [
          { key: 'device', label: 'Device', type: 'string' },
          { key: 'system', label: 'System', type: 'string' },
          { key: 'offline_count', label: 'Offline count', type: 'number' },
          { key: 'avg_offline_minutes', label: 'Average offline (min)', type: 'number' },
          { key: 'last_offline', label: 'Last offline', type: 'datetime' },
        ],
    rows,
    as_of: AS_OF,
    result_id: `mock-${body.analysis}-${body.start_date}-${body.end_date}`,
    calculation_version: 'mock-0',
    limitations: ['Mock data: values are generated, not measured.'],
    data_gaps: ['Mock data gap: no events were recorded for the last 2 hours.'],
  }
}

export async function mockAnalyticsExecute(body: RawAnalyticsRequest): Promise<RawDraftAnalyticsResult> {
  const mode = new URLSearchParams(window.location.search).get('mock')
  await delay(mode === 'slow' ? 3000 : 400)
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the analysis request failed.')
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Mock: your account cannot run analyses.')
  return build(body, mode === 'many' ? MANY : NORMAL)
}
