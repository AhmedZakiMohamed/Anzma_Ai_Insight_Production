import type { ReactNode } from 'react'
import type { AlertEvidence } from '@/api/models/alert_detail'
import { SafeValue } from '@/components/ui/SafeValue'
import { ExplanationView } from './ExplanationView'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { t, tf } from '@/lib/i18n'


function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function Pairs({ data }: { data: Record<string, unknown> }) {
  const entries = Object.entries(data)
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="break-words"><SafeValue value={v} /></dd>
        </div>
      ))}
    </dl>
  )
}

type AlertEvidenceExplanation = string | Record<string, unknown> | null

interface Props {
  evidence: AlertEvidence | null
  explanation: AlertEvidenceExplanation
  explanationSource: string | null
  /** Text when there is no evidence (default is worded for a single alert). */
  noneText?: string
  /** Incidents have no stored explanation: hide that section. Default true. */
  showExplanation?: boolean
  /** Replaces the "Evidence" title (null hides it). Default: the standard title. */
  heading?: string | null
  /** Hide the Thresholds section (incident evidence carries none). Default true. */
  showThresholds?: boolean
  /** Rendered at the top of the Explanation section (e.g. the Explain button). */
  explanationAction?: ReactNode
}

/** Facts, thresholds and events exactly as stored, plus the stored explanation. */
export function EvidencePanel({ evidence, explanation, explanationSource, noneText, showExplanation = true, heading, showThresholds = true, explanationAction }: Props) {
  return (
    <div className="space-y-5">
      {heading !== null && <h2 className="text-base font-semibold">{heading ?? t('evidence.title')}</h2>}
      {evidence ? (
        <>
          <Section title={t('evidence.facts')}><Pairs data={evidence.facts} /></Section>
          {showThresholds && <Section title={t('evidence.thresholds')}><Pairs data={evidence.thresholds} /></Section>}
          <Section title={t('evidence.events')}>
            <p className="text-sm text-muted">{t('evidence.eventCount')}: {evidence.event_count}</p>
            {evidence.events.length === 0 && <p className="text-sm text-muted">{t('evidence.noEvents')}</p>}
            <ul className="divide-y divide-border">
              {evidence.events.map((e, i) => (
                <li key={`${e.source}-${e.record_id ?? e.event_id}-${i}`} className="space-y-1 py-2 text-sm first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{[e.ref, e.event_type].filter(Boolean).join(' · ') || t('common.na')}</span>
                    <RelativeTime iso={e.ts || null} />
                  </div>
                  <Pairs
                    data={{
                      [t('evidence.event.source')]: e.source || t('common.na'),
                      [t('evidence.event.value')]: e.unit && (e.value === null || typeof e.value !== 'object') ? `${String(e.value ?? '–')} ${e.unit}` : e.value,
                      [t('evidence.event.details')]: e.details,
                    }}
                  />
                </li>
              ))}
            </ul>
          </Section>
        </>
      ) : (
        <p className="text-sm text-muted">{noneText ?? t('evidence.none')}</p>
      )}
      {showExplanation && <Section title={t('evidence.explanation')}>
        {explanationAction}
        <ExplanationView explanation={explanation} />
        {explanation != null && explanationSource && (
          <p className="text-xs text-muted">{tf('evidence.explanation.source', { source: explanationSource })}</p>
        )}
      </Section>}
    </div>
  )
}
