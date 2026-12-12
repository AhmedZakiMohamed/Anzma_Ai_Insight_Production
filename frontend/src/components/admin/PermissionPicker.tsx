import { KeyRound } from 'lucide-react'
import { useMemo } from 'react'
import type { Permission } from '@/api/normalize'
import { Checkbox } from '@/components/ui/checkbox'
import { t, tf } from '@/lib/i18n'
import { categoryLabel } from './permText'

/**
 * Permissions grouped by category, with a select-all per group. Only codes from the server catalogue are offered;
 * codes already held that are not in the catalogue are kept untouched.
 */
export function PermissionPicker({ catalogue, value, onChange, disabled, idPrefix }: {
  catalogue: Permission[]
  value: string[]
  onChange: (next: string[]) => void
  disabled?: boolean
  idPrefix: string
}) {
  const groups = useMemo(() => {
    const map = new Map<string, Permission[]>()
    for (const p of catalogue) map.set(p.category, [...(map.get(p.category) ?? []), p])
    return [...map.entries()]
  }, [catalogue])
  const held = new Set(value)
  const set = (codes: string[], on: boolean) => {
    const next = new Set(value)
    for (const c of codes) {
      if (on) next.add(c)
      else next.delete(c)
    }
    onChange([...next])
  }

  return (
    <div className="space-y-3">
      {groups.map(([category, perms]) => {
        const codes = perms.map((p) => p.code)
        const n = codes.filter((c) => held.has(c)).length
        const gid = `${idPrefix}-${category}`
        return (
          <fieldset key={category} className="rounded-md border border-border">
            <legend className="sr-only">{categoryLabel(category)}</legend>
            <div className="flex items-center justify-between gap-2 border-b border-border bg-surface-2 px-3 py-1.5">
              <label className="flex items-center gap-2 text-sm font-medium">
                <Checkbox
                  id={gid}
                  disabled={disabled}
                  checked={n === codes.length}
                  indeterminate={n > 0 && n < codes.length}
                  onChange={(e) => set(codes, e.target.checked)}
                />
                {tf('perm.group.selectAll', { category: categoryLabel(category) })}
              </label>
              <span className="text-xs tabular-nums text-muted">{tf('perm.group.count', { n, total: codes.length })}</span>
            </div>
            <ul>
              {perms.map((p) => (
                <li key={p.code} className="border-b border-border last:border-b-0">
                  <label className="flex cursor-pointer items-start gap-2 px-3 py-2 text-sm">
                    <Checkbox className="mt-0.5" disabled={disabled} checked={held.has(p.code)} onChange={(e) => set([p.code], e.target.checked)} />
                    <span className="min-w-0">
                      <span className="flex flex-wrap items-center gap-x-2">
                        <span dir="ltr" className="font-medium">{p.code}</span>
                        {p.sensitive && (
                          <span className="inline-flex items-center gap-1 text-xs text-text" title={t('perm.sensitive.hint')}>
                            <KeyRound className="size-3" aria-hidden />
                            {t('perm.sensitive')}
                          </span>
                        )}
                      </span>
                      <span className="block text-xs text-muted">{p.description}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
        )
      })}
    </div>
  )
}
