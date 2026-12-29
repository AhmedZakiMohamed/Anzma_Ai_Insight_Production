import { X } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { usePeopleSearch } from '@/api/hooks/useTeams'
import type { TeamPerson } from '@/api/models/teams'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { t, tf } from '@/lib/i18n'
import { personName } from './teamLogic'

/** Type a name or email, pick from the results. `chosen` is what is picked now; one person or many is the caller's choice. */
export function PeopleField({ label, chosen, onPick, onRemove, disabledReason }: {
  label: string
  chosen: TeamPerson[]
  onPick: (p: TeamPerson) => void
  onRemove: (p: TeamPerson) => void
  /** Set = no new people can be picked (removing stays possible). */
  disabledReason?: string
}) {
  const id = useId()
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setQ(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])
  const search = usePeopleSearch(q)
  const open = !disabledReason && text.trim().length >= 2 && q.length >= 2
  const taken = new Set(chosen.map((p) => p.user_id))
  const matches = open ? search.data?.items ?? [] : []
  const results = matches.filter((p) => !taken.has(p.user_id))
  const status = !open ? '' : search.isFetching ? t('teams.people.searching')
    : search.error ? search.error.message
    : matches.length === 0 ? t('teams.people.none')
    : results.length === 0 ? t('teams.people.chosen')
    : tf(results.length === 1 ? 'teams.people.found.one' : 'teams.people.found.other', { n: results.length })

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      {chosen.length > 0 && (
        <ul className="space-y-1">
          {chosen.map((p) => (
            <li key={p.user_id} className="flex items-center justify-between gap-2 rounded-md border border-border bg-surface-2 py-1 ps-3 pe-1 text-sm">
              <span className="min-w-0 truncate">{personName(p)} <span className="text-muted" dir="ltr">{p.email}</span></span>
              <Button type="button" variant="ghost" size="icon-sm" aria-label={tf('teams.people.remove', { name: personName(p), field: label })} onClick={() => onRemove(p)}>
                <X aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Input
        id={id} type="search" name="person-search" value={text} autoComplete="off" spellCheck={false} disabled={!!disabledReason}
        placeholder={t('teams.people.placeholder')} aria-describedby={`${id}-status`}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter') e.preventDefault() }}
      />
      <p id={`${id}-status`} role="status" className="text-xs text-muted">{disabledReason ?? (status || t('teams.people.hint'))}</p>
      {results.length > 0 && (
        <ul className="rounded-md border border-border">
          {results.map((p) => (
            <li key={p.user_id}>
              <button
                type="button"
                className="flex w-full flex-wrap items-baseline gap-x-2 rounded-sm px-3 py-2 text-start text-sm hover:bg-surface-2 focus-visible:outline-offset-[-2px]"
                onClick={() => { onPick(p); setText(''); setQ('') }}
              >
                <span className="font-medium">{personName(p)}</span>
                <span className="text-muted" dir="ltr">{p.email}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
