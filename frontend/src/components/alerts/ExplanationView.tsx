import type { ReactNode } from 'react'
import { SafeValue } from '@/components/ui/SafeValue'
import { t } from '@/lib/i18n'

type Obj = Record<string, unknown>
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v)
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : v == null || v === '' ? [] : [v])

function Block({ title, items }: { title: string; items: unknown[] }) {
  if (items.length === 0) return null
  return (
    <div className="space-y-1">
      <h4 className="text-sm font-medium">{title}</h4>
      <ul className="list-disc space-y-1 ps-5 text-sm">
        {items.map((it, i) => (
          <li key={i} className="break-words"><SafeValue value={it} /></li>
        ))}
      </ul>
    </div>
  )
}

function KV({ label, value }: { label: string; value: unknown }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="break-words"><SafeValue value={value} /></dd>
    </>
  )
}

/** Explanation may be a string, a structured object, or null. Unknown shapes degrade to SafeValue. */
export function ExplanationView({ explanation }: { explanation: unknown }): ReactNode {
  if (explanation == null || explanation === '') return <p className="text-sm text-muted">{t('evidence.explanation.none')}</p>
  if (!isObj(explanation)) return <p className="max-w-prose text-sm leading-relaxed"><SafeValue value={explanation} /></p>
  const e = explanation
  const detailKeys = (['window', 'data_sufficiency', 'validation', 'evidence_verification'] as const).filter((k) => e[k] != null)
  const metaKeys = (['ai_source', 'model_used', 'tool_used', 'language'] as const).filter((k) => e[k] != null)
  return (
    <div className="space-y-3">
      {e.answer != null && <p className="max-w-prose text-sm leading-relaxed"><SafeValue value={e.answer} /></p>}
      <Block title={t('explanation.causes')} items={list(e.probable_causes)} />
      <Block title={t('explanation.recommendations')} items={list(e.recommendations)} />
      <Block title={t('explanation.limitations')} items={list(e.limitations)} />
      <Block title={t('explanation.references')} items={list(e.references)} />
      {detailKeys.length > 0 && (
        <details className="rounded-lg border border-border p-2 text-sm">
          <summary className="cursor-pointer font-medium">{t('explanation.details')}</summary>
          <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
            {detailKeys.map((k) => <KV key={k} label={t(`explanation.${k}`)} value={e[k]} />)}
          </dl>
        </details>
      )}
      {metaKeys.length > 0 && (
        <p className="flex flex-wrap gap-x-3 text-xs text-muted">
          {metaKeys.map((k) => (
            <span key={k}>{t(`explanation.${k}`)}: <SafeValue value={e[k]} /></span>
          ))}
        </p>
      )}
    </div>
  )
}
