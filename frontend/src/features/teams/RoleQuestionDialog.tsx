import { Loader2 } from 'lucide-react'
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** Confirmation with the "also remove the role?" choice. Without `removeLabel` it is a plain confirmation. */
export function RoleQuestionDialog({ open, pending, title, body, keepLabel, removeLabel, removeDenied, destructive, onCancel, onChoose }: {
  open: boolean
  pending: boolean
  title: string
  body: string
  keepLabel: string
  removeLabel?: string
  /** Why the role cannot be removed by this account. */
  removeDenied?: string
  destructive?: boolean
  onCancel: () => void
  onChoose: (removeRole: boolean) => void
}) {
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !pending) onCancel() }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{body}</AlertDialogDescription>
        </AlertDialogHeader>
        {removeLabel && removeDenied && <p className="text-sm text-muted">{removeDenied}</p>}
        <AlertDialogFooter>
          <AlertDialogCancel asChild>
            <Button variant="outline" disabled={pending}>{t('admin.confirm.cancel')}</Button>
          </AlertDialogCancel>
          <Button variant={destructive ? 'destructive' : 'default'} disabled={pending} aria-busy={pending} onClick={() => onChoose(false)}>
            {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
            {keepLabel}
          </Button>
          {removeLabel && (
            <Button variant="destructive" disabled={pending || !!removeDenied} onClick={() => onChoose(true)}>{removeLabel}</Button>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
