import { Loader2 } from 'lucide-react'
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** Resolve is final. Focus starts on Cancel (the safe button), Esc cancels, and only the explicit button confirms. */
export function ResolveConfirmDialog({ open, pending, title, onOpenChange, onConfirm }: {
  open: boolean
  pending: boolean
  title: string
  onOpenChange: (open: boolean) => void
  onConfirm: () => void
}) {
  return (
    <AlertDialog open={open} onOpenChange={(o) => !pending && onOpenChange(o)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('incident.resolve.title')}</AlertDialogTitle>
          <AlertDialogDescription>
            <span className="block font-medium text-text">{title}</span>
            {t('incident.resolve.body')}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel asChild>
            <Button variant="outline" disabled={pending}>{t('incident.resolve.cancel')}</Button>
          </AlertDialogCancel>
          <Button onClick={onConfirm} disabled={pending} aria-busy={pending}>
            {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
            {t('incident.action.resolve')}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
