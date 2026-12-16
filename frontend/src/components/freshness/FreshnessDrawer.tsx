import { ArrowRight } from 'lucide-react'
import type { FreshnessItem } from '@/api/normalize'
import { EmptyState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { FreshnessDot } from '@/components/ui/FreshnessDot'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatDateTime } from '@/lib/format'
import { t } from '@/lib/i18n'
import { Dash, WhatCell, WorkHours } from './SeriesCells'
import { causeLabel, durationText } from './seriesText'
import { Field, FIELDS } from './DrawerFields'

const Time = ({ iso }: { iso: string | null }) =>
  iso && !Number.isNaN(Date.parse(iso)) ? <time dateTime={iso} dir="ltr">{formatDateTime(iso)}</time> : <Dash />

function Body({ item, onViewGap }: { item: FreshnessItem; onViewGap: (i: FreshnessItem) => void }) {
  const gap = item.openGap
  return (
    <div className="space-y-5 px-4 pb-6">
      <dl className={FIELDS}>
        <Field label={t('freshness.field.building')}>{item.buildingCode}</Field>
        <Field label={t('freshness.field.source')}>{item.sourceCode ?? <Dash />}</Field>
        <Field label={t('freshness.field.what')}><WhatCell series={item} /></Field>
        <Field label={t('freshness.field.lastObserved')}><RelativeTime iso={item.lastObservedAt} /> <span className="text-muted">(<Time iso={item.lastObservedAt} />)</span></Field>
        <Field label={t('freshness.field.lastReceived')}><Time iso={item.lastReceivedAt} /></Field>
        <Field label={t('freshness.field.age')}>{durationText(item.ageSeconds)}</Field>
        <Field label={t('freshness.field.expected')}>{durationText(item.expectedIntervalSeconds)}</Field>
        <Field label={t('freshness.field.evaluated')}><Time iso={item.evaluatedAt} /></Field>
      </dl>
      <hr className="border-border" />
      <section aria-labelledby="fresh-gap-title" className="space-y-3">
        <h3 id="fresh-gap-title" className="text-sm font-medium">{t('freshness.drawer.gap.title')}</h3>
        {gap ? (
          <>
            <dl className={FIELDS}>
              <Field label={t('gaps.field.start')}><Time iso={gap.gapStart} /></Field>
              <Field label={t('gaps.field.detected')}><Time iso={gap.detectedAt} /></Field>
              <Field label={t('gaps.field.expected')}>{durationText(gap.expectedIntervalSeconds)}</Field>
              <Field label={t('gaps.field.workHours')}><WorkHours inWorkHours={gap.openedInWorkHours} /></Field>
              <Field label={t('gaps.field.cause')}>{causeLabel(gap.cause)}</Field>
            </dl>
            <Button variant="outline" size="sm" onClick={() => onViewGap(item)}>
              {t('freshness.drawer.gap.view')}
              <ArrowRight className="rtl:rotate-180" aria-hidden />
            </Button>
          </>
        ) : (
          <p className="text-sm text-muted">{t('freshness.drawer.gap.none')}</p>
        )}
      </section>
    </div>
  )
}

/** Row fields only: no per-series endpoint exists. Open state is the URL (?asset=KEY). */
export function FreshnessDrawer({ open, item, loading, onClose, onCloseFocus, onViewGap }: {
  open: boolean
  item: FreshnessItem | undefined
  loading: boolean
  onClose: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
  onViewGap: (i: FreshnessItem) => void
}) {
  return (
    <Sheet open={open} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-md" onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <SheetHeader>
          <SheetTitle className="text-xl" dir="ltr">{item ? item.assetCode : t('freshness.table.label')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-2">
              {item ? <FreshnessDot state={item.state} /> : t('freshness.drawer.description')}
            </div>
          </SheetDescription>
        </SheetHeader>
        {item && <Body item={item} onViewGap={onViewGap} />}
        {!item && loading && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {!item && !loading && (
          <div className="px-4">
            <EmptyState bare title={t('freshness.drawer.missing.title')} body={t('freshness.drawer.missing.body')} />
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
