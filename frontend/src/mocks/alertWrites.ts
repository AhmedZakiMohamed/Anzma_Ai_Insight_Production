// Mock for the Alerts write actions (module "alertsWrites"). Writes NOTHING: no request is sent and no data changes.
// URL switch (remembered for the session, `?mock=` clears it): ?mock=slow (3 s) | busy (409) | unavailable (503, model/database down)
// | error (500) | forbidden (403) | fallback (model unavailable, rule-built explanation) | rules (nothing explained).
import { ApiError } from '@/api/errors'
import type { RawDetectResult, RawExplainResult } from '@/api/models/alert_writes'
import { mockVariant } from './mode'

function wait(ms: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Aborted', 'AbortError'))
    const id = setTimeout(resolve, ms)
    signal?.addEventListener('abort', () => { clearTimeout(id); reject(new DOMException('Aborted', 'AbortError')) }, { once: true })
  })
}

async function gate(signal?: AbortSignal) {
  const mode = mockVariant()
  await wait(mode === 'slow' ? 3000 : 400, signal)
  if (mode === 'busy') throw new ApiError(409, 'CONFLICT', 'Mock: detection is already running.')
  if (mode === 'unavailable') throw new ApiError(503, 'UNAVAILABLE', 'Mock: unavailable.')
  if (mode === 'error') throw new ApiError(500, 'MOCK_ERROR', 'Mock: the request failed.')
  if (mode === 'forbidden') throw new ApiError(403, 'FORBIDDEN', 'Mock: missing permission.')
  return mode
}

export async function mockRunDetection(): Promise<RawDetectResult> {
  await gate()
  const now = new Date()
  return {
    as_of: now.toISOString(),
    window: { from: new Date(now.getTime() - 24 * 3600_000).toISOString(), to: now.toISOString() },
    detected: 7, new_alerts: 0, incidents_created: 0, alerts_attached: 0,
    limitations: ['Mock result: nothing was run and nothing was written.'],
  }
}

export async function mockExplainAlert(signal?: AbortSignal): Promise<RawExplainResult> {
  const mode = await gate(signal)
  const source = mode === 'fallback' ? 'fallback' : mode === 'rules' ? 'rules' : 'llm'
  return {
    answer: mode === 'rules'
      ? 'The database does not hold enough evidence to explain this alert. (mock)'
      : 'Mock explanation (plain text, <b>not</b> rendered as HTML): the sensor stayed above its threshold for 12 minutes.',
    language: 'en', tool_used: 'explain_alert', model_used: source === 'llm' ? 'mock-model' : null, ai_source: source,
    data_sufficiency: mode === 'rules' ? 'NO_DATA' : 'SUFFICIENT', window: null, evidence: [],
    references: { assets: [], incidents: [] },
    validation: { status: 'PASSED', scope: 'alert', checks_run: [], errors: [], attempts: 0 },
    limitations: source === 'fallback' ? ['The language model was unavailable; this explanation was built from the stored evidence.'] : [],
    recommendations: [], probable_causes: [], evidence_verification: null,
  }
}
