import { useState, type FormEvent } from 'react'
import { Play } from 'lucide-react'
import { ANALYSIS_TYPES } from '@/api/models/analytics'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, type MessageKey } from '@/lib/i18n'
import { validateReport, type ReportDraft, type ReportErrors } from './useAnalyticsParams'

interface Props {
  draft: ReportDraft
  buildingName?: string
  pending: boolean
  onChange: (patch: Partial<ReportDraft>) => void
  onRun: (d: ReportDraft) => void
}

function FieldError({ id, msg }: { id: string; msg?: MessageKey }) {
  return msg ? <p id={id} className="text-sm text-critical">{t(msg)}</p> : null
}

/** Report setup. Building is the global filter (read-only here); no other filters are sent. */
export function ReportForm({ draft, buildingName, pending, onChange, onRun }: Props) {
  const [submitted, setSubmitted] = useState(false)
  const errors: ReportErrors = submitted ? validateReport(draft) : {}

  const submit = (ev: FormEvent) => {
    ev.preventDefault()
    if (pending) return
    setSubmitted(true)
    if (Object.keys(validateReport(draft)).length === 0) onRun(draft)
  }

  return (
    <form onSubmit={submit} noValidate aria-busy={pending} className="space-y-4">
      <fieldset className="space-y-2" aria-describedby={errors.analysis ? 'rep-analysis-err' : undefined}>
        <legend className="mb-2 text-sm font-medium">{t('analytics.form.analysis')}</legend>
        {ANALYSIS_TYPES.map((a) => (
          <label
            key={a}
            className="flex cursor-pointer items-start gap-2 rounded-md border border-border p-2 has-[:checked]:border-primary has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2"
          >
            <input
              type="radio"
              name="analysis"
              value={a}
              checked={draft.analysis === a}
              onChange={() => onChange({ analysis: a })}
              className="mt-0.5 accent-primary"
            />
            <span>
              <span className="block text-sm font-medium">{t(`analytics.analysis.${a}` as MessageKey)}</span>
              <span className="block text-xs text-muted">{t(`analytics.analysis.${a}.hint` as MessageKey)}</span>
            </span>
          </label>
        ))}
        <FieldError id="rep-analysis-err" msg={errors.analysis} />
      </fieldset>

      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1.5">
          <Label htmlFor="rep-start">{t('analytics.form.start')}</Label>
          <Input
            id="rep-start"
            type="date"
            value={draft.start}
            max={draft.end || undefined}
            aria-invalid={!!errors.start}
            aria-describedby={errors.start ? 'rep-start-err' : undefined}
            onChange={(e) => onChange({ start: e.target.value })}
          />
          <FieldError id="rep-start-err" msg={errors.start} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="rep-end">{t('analytics.form.end')}</Label>
          <Input
            id="rep-end"
            type="date"
            value={draft.end}
            min={draft.start || undefined}
            aria-invalid={!!errors.end}
            aria-describedby={errors.end ? 'rep-end-err' : undefined}
            onChange={(e) => onChange({ end: e.target.value })}
          />
          <FieldError id="rep-end-err" msg={errors.end} />
        </div>
      </div>

      {draft.analysis === 'doors.after_hours' && (
        <div className="space-y-1.5">
          <Label htmlFor="rep-after">{t('analytics.form.after')}</Label>
          <Input
            id="rep-after"
            type="time"
            dir="ltr"
            value={draft.after}
            aria-invalid={!!errors.after}
            aria-describedby={errors.after ? 'rep-after-err rep-after-hint' : 'rep-after-hint'}
            onChange={(e) => onChange({ after: e.target.value })}
          />
          <p id="rep-after-hint" className="text-xs text-muted">{t('analytics.form.after.hint')}</p>
          <FieldError id="rep-after-err" msg={errors.after} />
        </div>
      )}

      <div className="space-y-0.5">
        <p className="text-sm font-medium">{t('analytics.form.building')}</p>
        <p className="text-sm">{buildingName ?? t('analytics.form.building.all')}</p>
        <p className="text-xs text-muted">{t('analytics.form.building.hint')}</p>
      </div>

      <Button type="submit" disabled={pending} aria-disabled={pending}>
        <Play aria-hidden />
        {pending ? t('analytics.form.running') : t('analytics.form.run')}
      </Button>
    </form>
  )
}
