// Mock analytics. Shapes follow the real samples (docs/contract-refresh.md "Analytics sample-verified drift"); all VALUES are invented.
// Switch (reload after changing; remembered for the session, `?mock=` clears it):
//   ?mock=data (default) | empty | truncated | limits | unknown | invalid | error | slow | forbidden
import { ApiError } from '@/api/errors'
import type { RawAnalyticsRequest, RawAnalyticsResult, RawEvidenceRef } from '@/api/models/analytics'
import { mockVariant } from './mode'

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const GENERATED = '2026-12-08T14:30:00.123456Z'

const refs = (n: number, seed: number): RawEvidenceRef[] =>
  Array.from({ length: n }, (_, i) => ({ event_id: 9000 + seed * 10 + i, source_event_id: `evt-${seed}-${i + 1}`, source_code: i % 2 ? 'MOCK_B' : 'MOCK_A' }))

function build(body: RawAnalyticsRequest, variant: string): RawAnalyticsResult {
  const doors = body.analysis === 'doors.after_hours'
  const count = variant === 'empty' ? 0 : variant === 'truncated' ? 50 : 6
  const building = body.building_code ?? null
  const rows = Array.from({ length: count }, (_, i) =>
    doors
      ? {
          building_code: building ?? ['MOCK-HQ', 'MOCK-ANNEX'][i % 2],
          door: `Mock door ${i + 1}`,
          location: `Mock floor ${(i % 3) + 1}`,
          observed_at_local: `${body.start_date}T${String(20 + (i % 4)).padStart(2, '0')}:${String((i * 7) % 60).padStart(2, '0')}:00`,
          timezone: 'Mock/Zone',
          evidence_refs: refs((i % 3) + 1, i),
        }
      : {
          building_code: building ?? ['MOCK-HQ', 'MOCK-ANNEX'][i % 2],
          device: `Mock device ${i + 1}`,
          offline_incidents: (i * 5) % 9 + 1,
          evidence_refs: refs((i % 3) + 1, i),
        },
  )
  const limitations =
    variant === 'limits'
      ? ['Mock limitation: the period start state is unknown.', 'Mock limitation: events without identity were skipped.', 'Mock limitation: completion was not confirmed.']
      : variant === 'empty' ? ['Mock limitation: completion was not confirmed.'] : []
  return {
    result_id: `mock-${body.analysis}-${variant}`,
    tool: body.analysis,
    parameters: {
      start_date: body.start_date,
      end_date: body.end_date,
      building_code: building,
      ...(doors ? { after_local: body.after_local ?? '20:00:00' } : { systems: ['CCTV', 'NETWORKING'] }),
    },
    generated_at: GENERATED,
    trace_id: 'mock-trace-0001',
    query_version: 'mock-0',
    status: 'PARTIAL',
    quality: 'SOURCE_RECORDS',
    complete: null,
    completeness: 'UNKNOWN',
    truncated: variant === 'truncated',
    columns: doors
      ? [
          { key: 'building_code', type: 'string' },
          { key: 'door', type: 'string' },
          { key: 'location', type: 'string' },
          { key: 'observed_at_local', type: 'datetime' },
          { key: 'timezone', type: 'string' },
          { key: 'evidence_refs', type: 'array' },
        ]
      : [
          { key: 'building_code', type: 'string' },
          { key: 'device', type: 'string' },
          { key: 'offline_incidents', type: 'integer' },
          { key: 'evidence_refs', type: 'array' },
        ],
    rows,
    total_rows: variant === 'truncated' ? 1250 : count,
    limitations,
    // Real responses also carry canonical_*, limitation_codes, ...: an unknown extra key proves they are tolerated.
    mock_extra: { ignored: true },
  }
}

export async function mockAnalyticsExecute(body: RawAnalyticsRequest): Promise<unknown> {
  const variant = mockVariant() ?? 'data'
  await delay(variant === 'slow' ? 3000 : 400)
  if (variant === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock error: the analysis request failed.')
  if (variant === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Mock: your account cannot run analyses.')
  if (variant === 'invalid') throw new ApiError(422, 'HTTP_422', 'after_local: Input should be a valid time')
  if (variant === 'unknown') return { message: 'Mock: a response that is not an analytics envelope', items: [1, 2] }
  return build(body, variant)
}
