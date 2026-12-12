import { t } from '@/lib/i18n'
import { AdminConfirmDialog } from './AdminConfirmDialog'

/** Shown when a form with unsaved changes is closed. Focus starts on "Keep editing". */
export function DiscardChangesDialog({ open, onKeep, onDiscard }: { open: boolean; onKeep: () => void; onDiscard: () => void }) {
  return (
    <AdminConfirmDialog
      open={open}
      pending={false}
      title={t('admin.discard.title')}
      body={t('admin.discard.body')}
      cancelLabel={t('admin.discard.keep')}
      confirmLabel={t('admin.discard.confirm')}
      destructive
      onOpenChange={(o) => { if (!o) onKeep() }}
      onConfirm={onDiscard}
    />
  )
}
