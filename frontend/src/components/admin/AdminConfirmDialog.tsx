import { Loader2 } from 'lucide-react'
import type { ReactNode } from 'react'
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { t } from '@/lib/i18n'

/** Generic confirmation. Focus starts on Cancel (the safe button), Esc cancels, only the explicit button confirms. */
export function AdminConfirmDialog({
  open, pending, title, body, children, confirmLabel, confirmDisabled, destructive, onOpenChange, onConfirm, onCloseFocus, cancelLabel,
}: {
  open: boolean
  pending: boolean
  title: string
  body?: string
  /** Extra content under the body (e.g. the typed-confirmation field). */
  children?: ReactNode
  /** Same wording as the opening button and the success toast. */
  confirmLabel: string
  confirmDisabled?: boolean
  destructive?: boolean
  onOpenChange: (open: boolean) => void
  onConfirm: () => void
  /** Returns true when it moved focus itself (back to the opening row). */
  onCloseFocus?: () => boolean
  cancelLabel?: string
}) {
  return (
    <AlertDialog open={open} onOpenChange={(o) => !pending && onOpenChange(o)}>
      <AlertDialogContent onCloseAutoFocus={(e) => { if (onCloseFocus?.()) e.preventDefault() }}>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          {body && <AlertDialogDescription>{body}</AlertDialogDescription>}
        </AlertDialogHeader>
        {children}
        <AlertDialogFooter>
          <AlertDialogCancel asChild>
            <Button variant="outline" disabled={pending}>{cancelLabel ?? t('admin.confirm.cancel')}</Button>
          </AlertDialogCancel>
          <Button variant={destructive ? 'destructive' : 'default'} onClick={onConfirm} disabled={pending || confirmDisabled} aria-busy={pending}>
            {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden />}
            {confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
