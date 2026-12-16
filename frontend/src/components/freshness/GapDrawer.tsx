import type { DataGap } from '@/api/normalize'
import { EmptyState, LoadingSkeleton } from '@/components/states'
import { SafeValue } from '@/components/ui/SafeValue'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatDateTime } from '@/lib/format'
import { t } from '@/lib/i18n'
import { Field, FIELDS } from './DrawerFields'
import { Dash, WhatCell, WorkHours } from './SeriesCells'
import { causeLabel, durationText, gapDurationText } from './seriesText'

const Time = ({ iso }: { iso: string | null }) =>
  iso && !Number.isNaN(Date.parse(iso)) ? <time dateTime={iso} dir="ltr">{formatDateTime(iso)}</time> : <Dash />

function Body({ gap }: { gap: DataGap }) {
  return (
    <div className="space-y-5 px-4 pb-6">
      <dl className={FIELDS}>
        <Field label={t('freshness.field.building')}>{gap.buildingCode}</Field>
        <Field label={t('freshness.field.source')}>{gap.sourceCode ?? <Dash />}</Field>
        <Field label={t('freshness.field.what')}><WhatCell series={gap} /></Field>
        <Field label={t('gaps.field.start')}><Time iso={gap.gapStart} /></Field>
        <Field label={t('gaps.field.end')}>{gap.gapEnd ? <Time iso={gap.gapEnd} /> : t('gaps.ongoing')}</Field>
        <Field label={t('gaps.field.duration')}>{gapDurationText(gap)}</Field>
        <Field label={t('gaps.field.detected')}><Time iso={gap.detectedAt} /></Field>
        <Field label={t('gaps.field.expected')}>{durationText(gap.expectedIntervalSeconds)}</Field>
        <Field label={t('gaps.field.workHours')}><WorkHours inWorkHours={gap.openedInWorkHours} /></Field>
        <Field label={t('gaps.field.cause')}>{causeLabel(gap.cause)}</Field>
        <Field label={t('gaps.field.causeUpdated')}><Time iso={gap.causeUpdatedAt} /></Field>
        <Field label={t('gaps.field.closedBy')}>{gap.closedBy ?? <Dash />}</Field>
        <Field label={t('gaps.field.closedAt')}><Time iso={gap.closedAt} /></Field>
        <Field label={t('gaps.field.evaluated')}><Time iso={gap.lastEvaluatedAt} /></Field>
      </dl>
      <hr className="border-border" />
      <section aria-labelledby="gap-history-title" className="space-y-2">
        <h3 id="gap-history-title" className="text-sm font-medium">{t('gaps.history.title')}</h3>
        {gap.causeHistory.length === 0 ? (
          <p className="text-sm text-muted">{t('gaps.history.none')}</p>
        ) : (
          // Entry shape is unknown (the sample is empty): every entry goes through SafeValue.
          <ol className="list-decimal space-y-2 ps-5 text-sm">
            {gap.causeHistory.map((entry, i) => (
              <li key={i}><SafeValue value={entry} /></li>
            ))}
          </ol>
        )}
      </section>
    </div>
  )
}

/** Row fields only: no gap detail endpoint exists. Open state is the URL (?gap=KEY). */
export function GapDrawer({ open, gap, loading, onClose, onCloseFocus }: {
  open: boolean
  gap: DataGap | undefined
  loading: boolean
  onClose: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
}) {
  return (
    <Sheet open={open} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-md" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl" dir="ltr">{gap ? gap.assetCode : t('gaps.table.label')}</SheetTitle>
          <SheetDescription>{t('gaps.drawer.description')}</SheetDescription>
        </SheetHeader>
        {gap && <Body gap={gap} />}
        {!gap && loading && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {!gap && !loading && (
          <div className="px-4">
            <EmptyState bare title={t('gaps.drawer.missing.title')} body={t('gaps.drawer.missing.body')} />
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
