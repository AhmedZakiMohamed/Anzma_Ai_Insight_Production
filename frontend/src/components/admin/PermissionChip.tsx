import { KeyRound } from 'lucide-react'
import { t } from '@/lib/i18n'
import { cn } from '@/lib/utils'

/** A permission code. Sensitive ones carry a key icon and the word "Sensitive", never color alone. */
export function PermissionChip({ code, description, sensitive }: { code: string; description?: string; sensitive?: boolean }) {
  return (
    <span
      title={description}
      className={cn(
        'inline-flex h-5 items-center gap-1 rounded-sm border px-1.5 text-xs',
        sensitive ? 'border-border-strong bg-surface-2 font-medium text-text' : 'border-border bg-surface text-muted',
      )}
    >
      <span dir="ltr">{code}</span>
      {sensitive && (
        <>
          <KeyRound className="size-3" aria-hidden />
          <span>{t('perm.sensitive')}</span>
        </>
      )}
    </span>
  )
}
