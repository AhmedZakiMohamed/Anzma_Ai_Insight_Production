import { Download, Loader2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { toast } from 'sonner'
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  downloadBlob, exportFileName, MAX_EXPORT_ROWS, writeJson, writeXlsx, type ExportDocument, type ExportFormat,
} from '@/lib/export'
import { formatNumber } from '@/lib/format'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { PrintReport } from './PrintReport'

/** TODO(permissions): /auth/me now exposes permissions (see usePermissions) but no caller passes `canExport` yet. `undefined` = unknown, so the menu stays enabled. */
export const REPORTS_EXPORT_PERMISSION = 'reports.export'

const ITEMS: { format: ExportFormat; label: MessageKey }[] = [
  { format: 'xlsx', label: 'export.xlsx' },
  { format: 'json', label: 'export.json' },
  { format: 'pdf', label: 'export.pdf' },
]

interface Props {
  /** Number of rows in the displayed result; `undefined` when there is no result (menu disabled). */
  rowCount?: number
  /** Builds the document from the displayed result at click time (already limited to MAX_EXPORT_ROWS). */
  getDocument: () => ExportDocument
  /** `false` = known missing permission (disabled with a tooltip). `undefined` = unknown. */
  canExport?: boolean
}

/** Shared export menu: Excel, JSON, PDF (print dialog). Client-side and interim; see docs/draft-shapes.md. */
export function ExportMenu({ rowCount, getDocument, canExport }: Props) {
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<ExportFormat>()
  const [printDoc, setPrintDoc] = useState<ExportDocument>()
  const [announce, setAnnounce] = useState('')

  const disabledReason =
    canExport === false ? t('export.noPermission') : rowCount === undefined ? t('export.noResult') : undefined
  const disabled = !!disabledReason || busy

  const done = useCallback((file: string, key: MessageKey = 'export.done') => {
    const msg = tf(key, { file })
    toast.success(msg)
    setAnnounce(msg)
  }, [])
  const failed = useCallback((e: unknown) => {
    const msg = tf('export.failed', { message: e instanceof Error ? e.message : String(e) })
    toast.error(msg)
    setAnnounce(msg)
  }, [])

  const run = useCallback(async (format: ExportFormat) => {
    setBusy(true)
    setAnnounce(t('export.busy'))
    try {
      const doc = getDocument()
      const file = exportFileName(doc.meta, format === 'pdf' ? 'pdf' : format)
      if (format === 'pdf') {
        setPrintDoc(doc)
        return // busy clears after printing (see effect)
      }
      downloadBlob(format === 'json' ? writeJson(doc) : await writeXlsx(doc), file)
      done(file)
    } catch (e) {
      failed(e)
    }
    setBusy(false)
  }, [getDocument, done, failed])

  // PDF = the browser's print dialog over a print-only view; the title becomes the suggested file name.
  useEffect(() => {
    if (!printDoc) return
    const file = exportFileName(printDoc.meta, 'pdf')
    const prevTitle = document.title
    const finish = () => {
      document.title = prevTitle
      setPrintDoc(undefined)
      setBusy(false)
    }
    window.addEventListener('afterprint', finish, { once: true })
    document.title = file.replace(/\.pdf$/, '')
    try {
      window.print()
      setTimeout(() => done(file, 'export.done.pdf'), 0)
    } catch (e) {
      window.removeEventListener('afterprint', finish)
      setTimeout(() => {
        failed(e)
        finish()
      }, 0)
    }
    return () => window.removeEventListener('afterprint', finish)
  }, [printDoc, done, failed])

  const choose = (format: ExportFormat) => {
    if ((rowCount ?? 0) > MAX_EXPORT_ROWS) setPending(format)
    else void run(format)
  }

  return (
    <>
      <DropdownMenu>
        <Tooltip>
          <TooltipTrigger asChild>
            {/* Focusable wrapper so the tooltip also explains a disabled button. */}
            <span tabIndex={disabledReason ? 0 : undefined} className="inline-flex">
              <DropdownMenuTrigger asChild disabled={disabled}>
                <Button variant="outline" size="sm" aria-busy={busy} aria-disabled={disabled}>
                  {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden /> : <Download aria-hidden />}
                  {busy ? t('export.busy') : t('export.button')}
                </Button>
              </DropdownMenuTrigger>
            </span>
          </TooltipTrigger>
          {disabledReason && <TooltipContent>{disabledReason}</TooltipContent>}
        </Tooltip>
        <DropdownMenuContent align="end">
          {ITEMS.map((i) => (
            <DropdownMenuItem key={i.format} onSelect={() => choose(i.format)}>{t(i.label)}</DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <span role="status" className="sr-only">{announce}</span>

      <AlertDialog open={!!pending} onOpenChange={(o) => !o && setPending(undefined)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('export.large.title')}</AlertDialogTitle>
            <AlertDialogDescription>
              {tf('export.large.body', { rows: formatNumber(rowCount ?? 0), max: formatNumber(MAX_EXPORT_ROWS) })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel asChild><Button variant="outline">{t('export.large.cancel')}</Button></AlertDialogCancel>
            <Button
              onClick={() => {
                const f = pending
                setPending(undefined)
                if (f) void run(f)
              }}
            >
              {tf('export.large.confirm', { max: formatNumber(MAX_EXPORT_ROWS) })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {printDoc && createPortal(<PrintReport doc={printDoc} />, document.body)}
    </>
  )
}
