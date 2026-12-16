import type { ReactNode } from 'react'
import type { EquipmentItem } from '@/api/normalize'
import { EmptyState, LoadingSkeleton } from '@/components/states'
import { HealthPill } from '@/components/ui/HealthPill'
import { RelativeTime } from '@/components/ui/RelativeTime'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatNumberOrNa } from '@/lib/format'
import { systemLabel } from './equipmentColumns'
import { t } from '@/lib/i18n'

const FIELDS = 'grid grid-cols-[8rem_1fr] gap-x-4 gap-y-1.5 text-sm tabular-nums'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted">{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Body({ item }: { item: EquipmentItem }) {
  return (
    <div className="space-y-5 px-4 pb-6">
      {item.reason && <p className="max-w-prose text-sm">{item.reason}</p>}
      <dl className={FIELDS}>
        <Field label={t('equipment.field.system')}>{systemLabel(item)}</Field>
        <Field label={t('equipment.field.building')}>{item.building || t('common.dash')}</Field>
        <Field label={t('equipment.field.floor')}>{formatNumberOrNa(item.floor)}</Field>
        <Field label={t('equipment.field.zone')}>{item.zone || t('common.dash')}</Field>
      </dl>
      <hr className="border-border" />
      <dl className={FIELDS}>
        <Field label={t('equipment.field.activeCriticals')}>{formatNumberOrNa(item.activeCriticals)}</Field>
        <Field label={t('equipment.field.criticals')}>{formatNumberOrNa(item.criticals)}</Field>
        <Field label={t('equipment.field.warnings')}>{formatNumberOrNa(item.warnings)}</Field>
        <Field label={t('equipment.field.faults')}>{formatNumberOrNa(item.faults)}</Field>
        <Field label={t('equipment.field.events')}>{formatNumberOrNa(item.events)}</Field>
        <Field label={t('equipment.field.lastSeen')}>{item.lastSeen ? <RelativeTime iso={item.lastSeen} /> : t('equipment.lastSeen.never')}</Field>
      </dl>
    </div>
  )
}

/** Row fields only: there is no asset detail endpoint. Open state is the URL (?asset=ID). */
export function EquipmentDrawer({ id, item, loading, onClose, onCloseFocus }: {
  id: number | undefined
  item: EquipmentItem | undefined
  loading: boolean
  onClose: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
}) {
  return (
    <Sheet open={id !== undefined} onOpenChange={(o) => !o && onClose()}>
      <SheetContent
        className="w-full overflow-y-auto sm:max-w-md"
        onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}
      >
        <SheetHeader>
          <SheetTitle className="text-xl">{item ? item.name || t('common.dash') : t('equipment.table.label')}</SheetTitle>
          <SheetDescription asChild>
            <div className="flex flex-wrap items-center gap-2">
              {item ? <HealthPill status={item.status} label={item.statusText} /> : t('equipment.drawer.description')}
            </div>
          </SheetDescription>
        </SheetHeader>
        {item && <Body item={item} />}
        {!item && loading && <div className="px-4"><LoadingSkeleton rows={6} /></div>}
        {!item && !loading && (
          <div className="px-4">
            <EmptyState bare title={t('equipment.drawer.missing.title')} body={t('equipment.drawer.missing.body')} />
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
